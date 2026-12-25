"""Stream recording bundles and sealed drawing histories to a verified CFR video."""

from fractions import Fraction
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time

from PIL import Image, ImageChops, ImageDraw

from ..protocol.models import VIDEO
from .bundle import RecordingBundle, file_hash
from .timeline import schedule
from ..protocol.validation import check


def _checker(size):
    tile = Image.new("RGB", (16, 16), "#F4F6F9")
    draw = ImageDraw.Draw(tile)
    for x, y in ((0, 0), (8, 8)):
        draw.rectangle((x, y, x+7, y+7), fill="#D8DCE3")
    row = Image.new("RGB", (size[0], 16))
    for x in range(0, size[0], 16):
        row.paste(tile, (x, 0))
    image = Image.new("RGB", size)
    for y in range(0, size[1], 16):
        image.paste(row, (0, y))
    return image


def _mask(a, b):
    r, g, blue, alpha = ImageChops.difference(a, b).split()
    return ImageChops.lighter(ImageChops.lighter(r, g), ImageChops.lighter(blue, alpha))


def _closest(mask, box, pos):
    x, y = round(pos[0])-box[0], round(pos[1])-box[1]
    if 0 <= x < mask.width and 0 <= y < mask.height and mask.getpixel((x, y)):
        return x+box[0], y+box[1]
    answer = None
    distance = math.inf
    for yy in sorted(range(mask.height), key=lambda row: abs(row-y)):
        dy = (yy-y)**2
        if dy > distance:
            break
        line = mask.crop((0, yy, mask.width, yy+1))
        if line.getbbox() is None:
            continue
        xx = min(mask.width-1, max(0, x))
        left = line.crop((0, 0, xx+1, 1)).getbbox()
        right = line.crop((xx, 0, mask.width, 1)).getbbox()
        for px in ([left[2]-1] if left else []) + ([xx+right[0]] if right else []):
            value = dy + (px-x)**2
            if value < distance:
                distance, answer = value, (px+box[0], yy+box[1])
    return answer


def _clipped_segment(a, b, box):
    # Restrict the search to the actual canvas and the changed area even for distant input points.
    lo, hi = 0., 1.
    for x, y, left, right in zip(a, b, box[:2], box[2:]):
        delta = y-x
        if delta == 0:
            if not left <= x <= right:
                return None
        else:
            t0, t1 = (left-x)/delta, (right-x)/delta
            lo, hi = max(lo, min(t0, t1)), min(hi, max(t0, t1))
    if hi < lo:
        return None
    return tuple(tuple(x+(y-x)*t for x, y in zip(a, b)) for t in (lo, hi))


def _cursor(row, mask, box, path, size):
    if not row["cursor"] or row["kind"] != "stroke" or mask.getbbox() is None:
        return None
    nominal = row["cursor"]
    if row["method"].startswith("pixel."):
        scale = row["pixel_scale"]
        hit = _closest(mask, box, [(v+.5)*scale-.5 for v in nominal])
        if hit:
            return "cell", (hit[0]//scale*scale, hit[1]//scale*scale), scale
        return None
    radius = max(3., row["brush_size"]/2)
    reach = radius+2.5

    def contact(x, y):
        if not (0 <= x < size[0] and 0 <= y < size[1]):
            return False
        area = (max(box[0], math.floor(x-reach)), max(box[1], math.floor(y-reach)),
                min(box[2], math.ceil(x+reach+1)), min(box[3], math.ceil(y+reach+1)))
        if area[0] >= area[2] or area[1] >= area[3]:
            return False
        sample = mask.crop((area[0]-box[0], area[1]-box[1], area[2]-box[0], area[3]-box[1]))
        if sample.getbbox() is None:
            return False
        hit = _closest(sample, area, (x, y))
        return hit and math.dist((x, y), hit) <= reach

    style = "fine" if row["brush_size"] < 8 else "ring"
    if contact(*nominal):
        return style, nominal, radius
    search = (max(0, box[0]-reach), max(0, box[1]-reach),
              min(size[0]-1, box[2]+reach), min(size[1]-1, box[3]+reach))
    for a, b in zip(reversed(path[:-1]), reversed(path[1:])):
        clipped = _clipped_segment(b, a, search)
        if clipped is None:
            continue
        tail, head = clipped
        n = max(1, math.ceil(math.dist(tail, head)/min(4., reach/2)))
        for i in range(n+1):
            point = tuple(x+(y-x)*i/n for x, y in zip(tail, head))
            if contact(*point):
                return style, point, radius
    return None


class _Board:
    def __init__(self, bundle, framing, view_scale, universal):
        self.scales = {name: view_scale or (max(1, min(16, round(576/base["height"])))
                                             if base["mode"] == "true_pixel" else 1)
                       for name, base in bundle.bases.items()}
        self.studio = framing == "studio"
        # Include the external indicator rim in the board at canvas edges.
        margin = 0
        if self.studio:
            margin = 32
            scale = self.scales[bundle.initial["file"]]
            for row in bundle.events:
                if row["kind"] == "reset":
                    scale = self.scales[row["base"]]
                if row["method"] == "input.stroke":
                    margin = max(margin, math.ceil(row["brush_size"]*scale/2)+6)
            margin += margin % 2
        dims = [max(b[k]*self.scales[b["file"]] for b in bundle.bases.values()) + 2*margin for k in ("width", "height")]
        self.size = tuple(n+n%2 if universal or self.studio else n for n in dims)
        if self.size[0] * self.size[1] > 67_108_864:
            raise ValueError("Video frame exceeds 67,108,864 pixels. Reduce view_scale or use tight framing.")
        self.image = Image.new("RGB", self.size, "#23262E")

    def reset(self, base, raw):
        self.zoom = z = self.scales[base["file"]]
        w, h = raw.width*z, raw.height*z
        self.x, self.y = (self.size[0]-w)//2, (self.size[1]-h)//2
        self.image.paste("#23262E", (0, 0, *self.size))
        if self.studio:
            ImageDraw.Draw(self.image).rectangle((self.x-1, self.y-1, self.x+w, self.y+h), outline="#4B5262")
        self.background = _checker((w, h))
        self.previous = raw.copy()
        self.paste(raw, (0, 0, *raw.size))

    def paste(self, patch, box):
        z = self.zoom
        area = tuple(v*z for v in box)
        if z != 1:
            patch = patch.resize((patch.width*z, patch.height*z), Image.Resampling.NEAREST)
        flat = self.background.crop(area)
        flat.paste(patch, (0, 0), patch.getchannel("A"))
        self.image.paste(flat, (self.x+area[0], self.y+area[1]))

    def output(self, tip):
        if tip is None:
            return self.image.tobytes()
        kind, point, extent = tip
        x, y = round(point[0]*self.zoom)+self.x, round(point[1]*self.zoom)+self.y
        r = round(extent*self.zoom)
        pad = r+7
        saved_box = (max(0, x-pad), max(0, y-pad), min(self.size[0], x+pad+1), min(self.size[1], y+pad+1))
        saved = self.image.crop(saved_box)
        draw = ImageDraw.Draw(self.image)
        dark, light = "#161B20", "#FAF9F6"
        if kind == "cell":
            draw.rectangle((x-2, y-2, x+r+1, y+r+1), outline=dark)
            draw.rectangle((x-1, y-1, x+r, y+r), outline=light)
        else:
            draw.ellipse((x-r-2, y-r-2, x+r+2, y+r+2), outline=dark, width=2)
            draw.ellipse((x-r, y-r, x+r, y+r), outline=light)
            if kind == "fine":
                for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                    draw.line((x+(r+2)*dx, y+(r+2)*dy, x+(r+5)*dx, y+(r+5)*dy), fill=dark, width=2)
                    draw.point((x+(r+4)*dx, y+(r+4)*dy), fill=light)
        data = self.image.tobytes()
        self.image.paste(saved, saved_box[:2])
        return data


def _atoms(path):
    positions = {}
    size = path.stat().st_size
    with path.open("rb") as stream:
        while stream.tell() < size:
            start = stream.tell()
            header = stream.read(8)
            if len(header) != 8:
                raise ValueError("Truncated MP4 atom")
            length, kind = struct.unpack(">I4s", header)
            if length == 1:
                length = int.from_bytes(stream.read(8), "big")
            elif length == 0:
                length = size-start
            if length < stream.tell()-start or start+length > size:
                raise ValueError("Invalid MP4 atom length")
            positions.setdefault(kind, start)
            stream.seek(start+length)
    return positions


_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_FFMPEG = os.environ.get("ARTLAB_FFMPEG", "ffmpeg")
_FFPROBE = os.environ.get("ARTLAB_FFPROBE", "ffprobe")


def verify_video(path, size, fps, frames, universal):
    probe = subprocess.run([_FFPROBE, "-v", "error", "-count_packets", "-show_streams", "-of", "json", str(path)],
                           capture_output=True, creationflags=_FLAGS)
    if probe.returncode:
        raise OSError(probe.stderr.decode(errors="replace"))
    streams = json.loads(probe.stdout)["streams"]
    if len(streams) != 1:
        raise ValueError("Expected one H.264 video stream")
    s = streams[0]
    if not (s["codec_name"] == "h264" and (s["width"], s["height"]) == size and
            Fraction(s["avg_frame_rate"]) == Fraction(s["r_frame_rate"]) == fps and
            int(s["nb_frames"]) == int(s["nb_read_packets"]) == frames):
        raise ValueError("Encoded stream dimensions, cadence or frame count differ from the schedule")
    if universal and (s["pix_fmt"], s.get("color_range"), s.get("color_space"), s.get("color_primaries"),
                      s.get("color_transfer")) != ("yuv420p", "tv", "bt709", "bt709", "bt709"):
        raise ValueError("Universal stream is missing the specified YUV format or BT.709 metadata")
    if not universal and s["pix_fmt"] != "gbrp":
        raise ValueError("Archival stream is missing planar RGB")
    atoms = _atoms(path)
    if not (b"moov" in atoms and b"mdat" in atoms and atoms[b"moov"] < atoms[b"mdat"]):
        raise ValueError("MP4 faststart verification failed")
    decode = subprocess.run([_FFMPEG, "-nostdin", "-v", "error", "-xerror", "-err_detect", "explode", "-i", str(path),
                             "-map", "0:v:0", "-progress", "pipe:1", "-nostats", "-fps_mode", "passthrough",
                             "-f", "null", "-"], capture_output=True, creationflags=_FLAGS)
    if decode.returncode:
        raise OSError(decode.stderr.decode(errors="replace"))
    progress = dict(line.split("=", 1) for line in decode.stdout.decode().splitlines() if "=" in line)
    decoded = int(progress.get("frame", -1))
    if decoded != frames or progress.get("progress") != "end":
        raise ValueError(f"Decoded {decoded} frames from a {frames}-frame schedule")
    return {"pix_fmt": s["pix_fmt"], "yuv420p": s["pix_fmt"] == "yuv420p", "color_space": s.get("color_space"),
            "color_range": s.get("color_range"), "color_transfer": s.get("color_transfer"),
            "color_primaries": s.get("color_primaries"), "moov_offset": atoms[b"moov"], "mdat_offset": atoms[b"mdat"],
            "moov_before_mdat": True, "decoded_frames": decoded, "decode_exit": decode.returncode}


def video_export(recording_dir, output_path, *, _frame_index=None, **options):
    params = {"recording_dir": os.fspath(recording_dir), "output_path": os.fspath(output_path), **options}
    check(VIDEO.schema, params)
    if "frames_per_stroke" in options and "strokes_per_second" in options:
        raise ValueError("Choose one fixed stroke rate")
    opts = {k: options.get(k, spec.get("default")) for k, spec in VIDEO.schema["properties"].items()}
    if opts["min_duration_s"] and opts["max_duration_s"] and opts["min_duration_s"] > opts["max_duration_s"]:
        raise ValueError("min_duration_s exceeds max_duration_s")
    dest = Path(output_path).resolve()
    if dest.suffix.lower() != ".mp4" or Path(output_path).suffix.lower() != ".mp4":
        raise ValueError("output_path must end in .mp4")
    start = time.perf_counter()
    source = Path(recording_dir).resolve()
    history = {k: options[k] for k in ("from_step", "to_step", "substrokes", "renderer") if k in options}
    if source.suffix.lower() == ".artlab" and not source.is_dir():
        from .history_video import HistoryVideo
        if not source.is_file():
            raise ValueError("Expected an existing .artlab history")
        if os.path.lexists(output_path):
            raise FileExistsError(f"Output already exists: {output_path}")
        opts["framing"] = options.get("framing", "tight")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".artlab-history-", dir=dest.parent) as work:
            with tempfile.TemporaryFile(dir=work) as spool:
                try:
                    bundle = HistoryVideo(source, spool, work, **history)
                except (IndexError, KeyError, TypeError, AttributeError, OverflowError) as exc:
                    raise ValueError("Invalid history metadata") from exc
                return _encode(bundle, dest, opts, start, history=True, frame_index=_frame_index) | bundle.report
    if history:
        raise ValueError("Step range, substrokes and renderer require a .artlab file")
    opts["framing"] = options.get("framing", "studio")
    opts["target_duration_s"] = options.get("target_duration_s", 45.)
    bundle = RecordingBundle(recording_dir)
    return _encode(bundle, dest, opts, start)


def _encode(bundle, dest, opts, start, *, history=False, frame_index=None):
    intro, spans, outro = schedule(bundle.events, **{key: opts[key] for key in (
        "fps", "timing_mode", "target_duration_s", "min_duration_s", "max_duration_s", "strokes_per_second",
        "frames_per_stroke", "path_pixels_per_second", "phase_pause_s", "intro_hold_s", "outro_hold_s")})
    fps = opts["fps"]
    if history and not spans and opts["timing_mode"] == "adaptive":
        # A single-step range can be useful as a clean hold in an edit.
        goal = max(round((opts["target_duration_s"] or 0) * fps), math.ceil((opts["min_duration_s"] or 0) * fps))
        if opts["max_duration_s"]:
            goal = min(goal, math.floor(opts["max_duration_s"] * fps))
        outro = max(outro, goal-intro)
    expected = intro + sum(n+p for n, p in spans.values()) + outro
    if history:
        if opts["max_duration_s"] and expected > math.floor(opts["max_duration_s"] * fps):
            raise ValueError(f"max_duration_s is too short. This timing requires {expected} frames.")
        if opts["min_duration_s"] and expected < math.ceil(opts["min_duration_s"] * fps):
            raise ValueError(f"This timing provides only {expected} frames, below min_duration_s.")
        bundle.report["reconstructed_intermediates"] = sum(
            bundle.events[i]["sub_index"] < bundle.events[i]["sub_total"] for i in spans)
    universal = opts["codec_profile"] == "universal"
    board = _Board(bundle, opts["framing"], opts["view_scale"], universal)
    width, height = board.size
    cmd = [_FFMPEG, "-hide_banner", "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
           "-video_size", f"{width}x{height}", "-framerate", str(fps), "-i", "pipe:0", "-an", "-fps_mode", "cfr"]
    if universal:
        color_filter = ("scale=out_color_matrix=bt709:out_range=tv,"
                        "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709")
        cmd.extend(["-filter_threads", "4", "-vf", color_filter, "-c:v", "libx264",
                    "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709",
                    "-pix_fmt", "yuv420p", "-crf", "15", "-colorspace", "bt709", "-color_primaries", "bt709",
                    "-color_trc", "bt709", "-color_range", "tv"])
    else:
        cmd.extend(["-c:v", "libx264rgb", "-crf", "0", "-pix_fmt", "rgb24"])
    cmd.extend(["-preset", "fast", "-threads", "12", "-movflags", "+faststart"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    cursor_steps = frames = 0
    with tempfile.TemporaryDirectory(prefix=".krita-video-", dir=dest.parent) as work:
        tmp = Path(work)/"video.mp4"
        with tempfile.TemporaryFile() as log, subprocess.Popen([*cmd, str(tmp)], stdin=subprocess.PIPE, stderr=log,
                                                               stdout=subprocess.DEVNULL, creationflags=_FLAGS) as proc:
            def emit(n, tip=None):
                nonlocal frames
                if n:
                    data = board.output(tip)
                    for _ in range(n):
                        proc.stdin.write(data)
                    frames += n

            dirty = None
            path = []
            try:
                projections = bundle.projections(spans) if history else bundle.projections()
                for row, base, raw, box in projections:
                    if box is None:
                        board.reset(base, raw)
                    if row is None:
                        emit(intro)
                        if frame_index is not None and (intro or not spans):
                            frame_index[bundle.report["from_step"]] = dict(first_frame=0, completion_frame=0,
                                                                          last_frame=frames-1)
                        continue
                    if box is not None:
                        dirty = box if dirty is None else (min(dirty[0], box[0]), min(dirty[1], box[1]),
                                                           max(dirty[2], box[2]), max(dirty[3], box[3]))
                    path.extend(row["path_points"])
                    if row["seq"] not in spans:
                        continue
                    tip = None
                    if dirty is not None:
                        patch = raw.crop(dirty)
                        if opts["show_cursor"] and row["kind"] == "stroke":
                            mask = _mask(board.previous.crop(dirty), patch)
                            tip = _cursor(row, mask, dirty, path, raw.size)
                            cursor_steps += tip is not None
                        board.paste(patch, dirty)
                        board.previous.paste(patch, dirty[:2])
                    dirty = None
                    path.clear()
                    dwell, pause = spans[row["seq"]]
                    if frame_index is not None:
                        # Only emitted projections have a position on the edit timeline.
                        entry = frame_index.setdefault(row["history_step"], dict(first_frame=frames))
                        entry["last_frame"] = frames + dwell + pause - 1
                        if row["sub_index"] == row["sub_total"]:
                            entry["completion_frame"] = frames
                    emit(dwell, tip)
                    emit(pause)
                emit(outro)
                if frame_index:
                    frame_index[next(reversed(frame_index))]["last_frame"] = frames-1
                proc.stdin.close()
                code = proc.wait()
            except BrokenPipeError:
                code = proc.wait()
            except BaseException:
                proc.kill()
                raise
            if code:
                log.seek(0)
                raise OSError(f"FFmpeg encoder exited {code}. {log.read().decode(errors='replace')}")
        if frames != expected:
            raise ValueError("Frame count differs from the presentation schedule")
        encoded = time.perf_counter()
        verified = verify_video(tmp, board.size, fps, frames, universal) if opts["verify"] else {}
        digest = file_hash(tmp)
        byte_count = tmp.stat().st_size
        if history:
            if os.name == "nt":
                tmp.rename(dest)
            else:
                os.link(tmp, dest)
        else:
            os.replace(tmp, dest)
    return {"ok": True, "recording_dir": str(bundle.directory.resolve()), "output_path": str(dest),
            "timing_mode": opts["timing_mode"], "codec_profile": opts["codec_profile"], "framing": opts["framing"],
            "width": width, "height": height, "fps": fps, "frames": frames, "duration_s": frames/fps,
            "bytes": byte_count, "sha256": digest, "visible_operations": bundle.manifest["recorded_operations"],
            "recorded_frames": len(bundle.events), "substroke_steps": sum(e["sub_total"] > 1 for e in bundle.events),
            "displayed_steps": len(spans), "displayed_substroke_steps": sum(bundle.events[i]["sub_total"] > 1 for i in spans),
            "cursor_steps": cursor_steps, "show_cursor": opts["show_cursor"],
            "encode_s": encoded-start, "total_s": time.perf_counter()-start, "verified": opts["verify"], **verified}
