"""Stream composite changes from archived RGBA8 paint devices, not brush replays."""

from contextlib import ExitStack
from functools import lru_cache
from hashlib import shake_256
from pathlib import Path

from PIL import Image, ImageChops

from .replay import _instance, _snapshot


class _NativeRequired(Exception):
    pass


def _color(value):
    b, g, r, a = bytes.fromhex(value)
    return r, g, b, a


@lru_cache(maxsize=256)
def _opacity(value):
    return [round(i * value / 255) for i in range(256)]


def _layers(meta):
    """Top first. A global selection does not appear in the canvas projection."""
    layers = [layer for layer in meta["layers"] if layer["type"] != "KisSelectionMask"]
    if not any(layer["type"] == "KisPaintLayer" for layer in layers):
        raise ValueError("Missing paint layer in history")
    for layer in layers:
        if (type(layer["visible"]) is not bool or not 0 <= layer["opacity"] <= 1
                or type(layer["depth"]) is not int or not layer["uuid"]
                or (layer["type"] == "KisPaintLayer") != ("default_pixel" in layer)):
            raise ValueError("Invalid history layer properties")
    return layers


def _signature(meta, layers):
    # Selection, active layer, name and lock changes alone do not affect rendering.
    props = ("uuid", "parent_uuid", "depth", "type", "visible", "opacity", "blend_mode", "x", "y",
             "default_pixel", "alpha_default", "channel_flags", "inherit_alpha", "pass_through", "filter_settings")
    return (meta.get("profile"), meta.get("background"), tuple(tuple(l.get(k) for k in props) for l in layers))


def _tree(meta, layers):
    if meta.get("profile") not in (None, "sRGB-elle-V2-srgbtrc.icc"):
        raise _NativeRequired
    tree = {None: []}
    stack = []
    for layer in layers:
        uid = layer["uuid"]
        depth = layer["depth"]
        if not 0 <= depth <= len(stack):
            raise ValueError("Invalid history layer depth")
        del stack[depth:]
        parent = stack[-1] if stack else None
        if layer.get("parent_uuid") and layer["parent_uuid"].strip("{}") != parent:
            raise ValueError("Invalid history layer parent")
        kind = layer["type"]
        if (kind not in ("KisPaintLayer", "KisGroupLayer", "KisTransparencyMask")
                or layer.get("pass_through") or layer.get("inherit_alpha")
                or not all(layer.get("channel_flags", [])) or layer.get("x", 0) or layer.get("y", 0)
                or layer["blend_mode"] not in ("normal", "overlay", "dissolve")):
            raise _NativeRequired
        if kind == "KisTransparencyMask" and (not parent or layer["opacity"] != 1 or "alpha_default" not in layer):
            raise _NativeRequired
        if kind != "KisTransparencyMask":
            stack.append(uid)
        tree[uid] = []
        tree[parent].append(layer)
    return tree


def _device(frame, layer, index):
    uid = layer["uuid"]
    if layer["type"] == "KisTransparencyMask":
        raw = frame.alpha_tiles[uid].get(index)
        if raw is None:
            return Image.new("L", (64, 64), layer["alpha_default"])
        return Image.frombytes("L", (64, 64), raw)
    raw = frame.tiles[uid].get(index)
    if raw is None:
        color = _color(layer["default_pixel"])
        return Image.new("RGBA", (64, 64), color) if color[3] else None
    return Image.frombytes("RGBA", (64, 64), raw, "raw", "BGRA")


def _composite(frame, tree, index, effects, parent=None):
    base = _color(frame.metadata.get("background", "00000000")) if parent is None else (0, 0, 0, 0)
    dst = Image.new("RGBA", (64, 64), base)
    for layer in reversed(tree[parent]):
        if not layer["visible"] or not layer["opacity"] or layer["type"] == "KisTransparencyMask":
            continue
        uid = layer["uuid"]
        if layer["type"] == "KisGroupLayer":
            src = _composite(frame, tree, index, effects, uid)
        else:
            src = _device(frame, layer, index)
            if src is None:
                continue
        for mask in tree[uid]:
            if mask["type"] == "KisTransparencyMask" and mask["visible"]:
                src.putalpha(ImageChops.multiply(src.getchannel("A"), _device(frame, mask, index)))
        if layer["opacity"] != 1:
            src.putalpha(src.getchannel("A").point(_opacity(round(layer["opacity"] * 255))))
        if layer["blend_mode"] == "dissolve":
            # Krita uses a thread-local random source. Its values aren't in a tile
            # archive. A spatially stable threshold prevents temporal flicker.
            effects.add("stable_dissolve")
            noise = shake_256(f"{uid}:{index}".encode()).digest(4096)
            threshold = Image.frombytes("L", (64, 64), noise)
            # Native test is alpha != 0 and random_byte <= alpha.
            mask = ImageChops.subtract(src.getchannel("A"), threshold.point(lambda x: max(0, x-1)))
            src.putalpha(mask.point(lambda x: 255 if x else 0))
        elif layer["blend_mode"] == "overlay":
            if dst.getchannel("A").getextrema()[0] != 255:
                raise _NativeRequired
            result = ImageChops.overlay(dst, src)
            result.putalpha(src.getchannel("A"))
            src = result
        dst = Image.alpha_composite(dst, src)
    return dst


def _dirty(previous, current, layers):
    changed = set()
    for layer in layers:
        uid = layer["uuid"]
        before = previous.tiles.get(uid, previous.alpha_tiles.get(uid))
        after = current.tiles.get(uid, current.alpha_tiles.get(uid))
        if before is not after:
            for index in before.keys() | after.keys():
                if before.get(index) != after.get(index):
                    changed.add(index)
    return changed


class Projector(ExitStack):
    """Maintain one current canvas. Open a private Krita only when needed."""

    def __init__(self, archive, work, native=False):
        super().__init__()
        self.archive = archive
        self.work = Path(work)
        self.native = native
        self.client = None
        self.previous = self.signature = self.canvas = None
        self.effects = set()
        self.native_count = 0
        self.local_count = 0

    def _native(self, step):
        if self.client is None:
            self.client, _ = self.enter_context(_instance(self.work, None))
        self.client.call("document.open", {"path": str(self.archive), "history_step": step})
        try:
            image = _snapshot(self.client)
            self.native_count += 1
            return image
        finally:
            self.client.call("document.close", {"force": True})

    def apply(self, frame):
        """Return the new canvas and the region in which changes are possible."""
        meta = frame.metadata
        size = w, h = meta["width"], meta["height"]
        if any(type(n) is not int for n in size) or min(size) < 1 or w*h > 67_108_864:
            raise ValueError("History video requires a canvas between 1 and 67,108,864 pixels")
        layers = _layers(meta)
        signature = _signature(meta, layers)
        reset = self.canvas is None or self.canvas.size != size or self.signature != signature
        whole = (0, 0, w, h)
        dirty = None if reset else _dirty(self.previous, frame, layers)
        self.previous, self.signature = frame, signature
        if dirty is not None and not dirty:
            return self.canvas, None
        try:
            if self.native:
                raise _NativeRequired
            tree = _tree(meta, layers)
            if reset:
                self.canvas = Image.new("RGBA", size)
                dirty = ((x, y) for y in range((h+63)//64) for x in range((w+63)//64))
            left, top, right, bottom = w, h, 0, 0
            for tx, ty in dirty:
                x, y = tx*64, ty*64
                if 0 <= x < w and 0 <= y < h:
                    self.canvas.paste(_composite(frame, tree, (tx, ty), self.effects), (x, y))
                    left, top = min(left, x), min(top, y)
                    right, bottom = max(right, x+64), max(bottom, y+64)
            box = (left, top, min(w, right), min(h, bottom)) if right else None
            self.local_count += 1
        except _NativeRequired:
            if any(layer["blend_mode"] == "dissolve" for layer in layers):
                self.effects.add("native_random_dissolve")
            self.canvas = self._native(frame.seq)
            if self.canvas.size != size:
                raise ValueError("Native projection does not match history canvas dimensions")
            box = whole
        return self.canvas, box
