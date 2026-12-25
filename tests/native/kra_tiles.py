"""Read static RGBA8 paint devices directly from Krita's version 2 tile streams."""

from io import BytesIO
from pathlib import Path
from uuid import UUID
from xml.etree import ElementTree
from zipfile import ZipFile


_HEADER = b"VERSION 2\nTILEWIDTH 64\nTILEHEIGHT 64\nPIXELSIZE 4\nDATA "
_PIXELS = 64 * 64
_TILE_BYTES = _PIXELS * 4


def _paint_layers(kra: ZipFile) -> dict[str, str]:
    image = ElementTree.fromstring(kra.read("maindoc.xml")).find("{*}IMAGE")
    if image is None:
        raise ValueError("Missing KRA image")
    paths = {}
    for layer in image.findall(".//{*}layer[@nodetype='paintlayer']"):
        space = layer.get("colorspacename", image.get("colorspacename"))
        if space != "RGBA" or layer.get("keyframes"):
            raise ValueError("Expected a static RGBA8 paint layer")
        uid = str(UUID(layer.attrib["uuid"]))
        if uid in paths:
            raise ValueError(f"Duplicate KRA layer UUID {uid}")
        paths[uid] = f"{image.attrib['name']}/layers/{layer.attrib['filename']}"
    return paths


def _decode_tile(data: bytes) -> bytes:
    # KisTileCompressor2 stores raw tiles interleaved, compressed tiles in planes.
    if data[0] == 0 and len(data) == _TILE_BYTES + 1:
        return data[1:]
    if data[0] != 1:
        raise ValueError("Invalid KRA tile flag or raw size")

    planes = bytearray()
    pos = 1
    while pos < len(data):
        control = data[pos]
        pos += 1
        if control < 32:
            end = pos + control + 1
            if end > len(data):
                raise ValueError("Truncated LZF literal")
            planes.extend(data[pos:end])
            pos = end
        else:
            length = control >> 5
            if pos + (length == 7) >= len(data):
                raise ValueError("Truncated LZF match")
            if length == 7:
                length += data[pos]
                pos += 1
            length += 2
            distance = ((control & 31) << 8) + data[pos] + 1
            pos += 1
            if distance > len(planes):
                raise ValueError("Invalid LZF match distance")
            # A match can overlap its own output, repeating the same prefix.
            start = len(planes) - distance
            prefix = planes[start:start + length]
            planes.extend((prefix * ((length + distance - 1) // distance))[:length])
        if len(planes) > _TILE_BYTES:
            raise ValueError("Oversized LZF tile")
    if len(planes) != _TILE_BYTES:
        raise ValueError("Incomplete LZF tile")

    pixels = bytearray(_TILE_BYTES)
    for channel in range(4):
        pixels[channel::4] = planes[channel * _PIXELS:(channel + 1) * _PIXELS]
    return bytes(pixels)


def _read_tiles(data: bytes) -> dict[tuple[int, int], bytes]:
    stream = BytesIO(data)
    if stream.read(len(_HEADER)) != _HEADER:
        raise ValueError("Unsupported KRA tile header")
    count = int(stream.readline())
    tiles = {}
    for _ in range(count):
        x, y, codec, size = stream.readline().split(b",")
        x, y, size = int(x), int(y), int(size)
        key = x // 64, y // 64
        if x % 64 or y % 64 or key in tiles:
            raise ValueError(f"Misaligned or duplicate KRA tile at {(x, y)}")
        if codec != b"LZF" or not 1 <= size <= _TILE_BYTES + 1:
            raise ValueError(f"Unsupported KRA tile format at {(x, y)}")
        payload = stream.read(size)
        if len(payload) != size:
            raise ValueError(f"Truncated KRA tile at {(x, y)}")
        tiles[key] = _decode_tile(payload)
    if count < 0 or stream.read(1):
        raise ValueError("Invalid KRA tile count")
    return tiles


def layer_tiles(path: Path) -> dict[str, dict[tuple[int, int], bytes]]:
    """Map layer UUIDs to device-local (column, row) tiles of 64×64 BGRA pixels."""
    with ZipFile(path) as kra:
        return {uid: _read_tiles(kra.read(name)) for uid, name in _paint_layers(kra).items()}


def layer_defaults(path: Path) -> dict[str, bytes]:
    """Map layer UUIDs to the BGRA pixel used outside materialized tiles."""
    with ZipFile(path) as kra:
        defaults = {uid: kra.read(name + ".defaultpixel") for uid, name in _paint_layers(kra).items()}
        if any(len(pixel) != 4 for pixel in defaults.values()):
            raise ValueError("Invalid KRA default pixel size")
        return defaults
