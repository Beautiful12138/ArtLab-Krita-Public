"""Native v7 stroke inputs and shared resources. Run with -m tests.v7_brush."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
from uuid import uuid4
import xml.etree.ElementTree as ET
import zlib

from artlab.recording.history_inspect import history_inspect
from artlab.recording.tile_history import frames
from tests.tile_history import DEV, ROOT, pen, session


def paint(exe, directory, *, seeded):
    app = session(exe, directory)
    if seeded:
        app.env["KRITA_AGENT_REPLAY_SEED"] = "173"
    else:
        app.env.pop("KRITA_AGENT_REPLAY_SEED", None)
    with app as k:
        k.call("doc_create", width=256, height=192, fill_color="#FBFBFB")
        k.call("layer_create", name="Ink", placement="top")

        def line(y, **options):
            command = pen("Ink", 12, "#123ABC", (30, y), (212, y))
            reply = k.call("stroke", **(command | options))
            assert "_artlab_" not in json.dumps(reply), reply.keys()
            return reply.get("mark_id")

        ids = [line(20), line(40)]
        k.call("selection_rectangle", x=64, y=55, width=80, height=50)
        ids.append(line(75, size=24, color="#F08349", taper_start=.1,
                        dynamics={"size": [.2, 1.0], "speed": [.8, 1.5]}))
        k.call("selection_clear")
        ids.append(line(40, pointer_type="eraser"))
        ids.append(line(112, preset_name="f) Bristles-1 Details"))
        ids.append(line(136, preset_name="f) Bristles-1 Details", size=18))
        ids.append(line(114, preset_name="k) Blender Basic", size=20))
        k.call("observe_canvas")
        picture = k.images[0]
        ids.append(line(166, dispatch_mode="gui_tablet"))
        k.call("doc_close", force=True)
    return picture, ids


def verify(directory, ids, *, seeded):
    archive, = directory.glob("*.artlab")
    strokes = [f for f in frames(archive) if f.metadata["method"] == "input.stroke"]
    assert [f.metadata["mark_id"] for f in strokes] == ids
    brushes = [f.metadata["brush"] for f in strokes]
    first, second, dynamic, eraser, tip, resized, smudge, tablet = brushes
    assert first["capture"] == "resolved" and first["paintop_id"] == "paintbrush", first
    assert first["size"] == 12 and first["color"] == "#123ABC" and not first["selection"]
    assert first["sample_source"] == "params" and first["sample_count"] == 2
    assert first["preset_sha256"] == second["preset_sha256"] != dynamic["preset_sha256"]
    assert dynamic["selection"] and dynamic["selection_scope"] == "global"
    assert dynamic["dynamics"] == strokes[2].metadata["params"]["dynamics"]
    assert dynamic["sample_count"] > 2 and dynamic["sample_source"] == "json"
    assert eraser["eraser"] and not eraser["selection"]
    assert tip["preset_sha256"] != resized["preset_sha256"]
    assert tip["links"] == resized["links"] and tip["links"][0]["sha256"] in tip["resource_sha256"]
    assert smudge["paintop_id"] == "colorsmudge" and smudge["read_scope"] == "unknown"
    assert smudge["capture"] == "partial"
    assert tablet["capture"] == "unavailable" and tablet["dispatch_mode"] == "gui_tablet"
    assert not tablet["resource_sha256"] and tablet["seed_mode"] == "native_unobserved"
    for i, brush in enumerate(brushes[:-1], 1):
        assert not brush["deterministic"]
        assert brush["seed_mode"] == ("replay" if seeded else "captured")
        if seeded:
            assert brush["dab_seed"] == 173 + 73 * i
            assert brush["stroke_seed"] == 173 + 17 + 239 * i
        else:
            assert 0 <= brush["dab_seed"] < 2**32 and 0 <= brush["stroke_seed"] < 2**32

    with closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as db:
        resources = {}
        for key, payload in db.execute("SELECT hash,payload FROM resource"):
            raw = zlib.decompress(payload[4:])
            assert len(raw) == int.from_bytes(payload[:4], "big") and sha256(raw).digest() == key
            resources[key.hex()] = raw
    assert set(resources) == {key for brush in brushes for key in brush["resource_sha256"]}
    assert len(resources) < sum(len(b["resource_sha256"]) for b in brushes)
    assert resources[tip["links"][0]["sha256"]].startswith(b"\x89PNG")
    settings = ET.fromstring(resources[first["preset_sha256"]])
    assert settings.find("./param[@name='paintop']").text == "paintbrush"
    samples = json.loads(resources[dynamic["samples_sha256"]])
    assert len(samples) == dynamic["sample_count"] and samples[0]["pressure"] < .1
    assert samples[-1]["x"] == 212 and sum(p["dt_ms"] for p in samples) > 0
    detail = history_inspect(archive, stroke_step=strokes[2].seq)
    assert detail["brush"]["preset_sha256"] == dynamic["preset_sha256"]
    assert detail["point_count"] == 2 and "links" not in detail["brush"]

    # A resource failure must be visible to the inspector, while the pixels
    # are still recoverable without access to the original brush or preset.
    damaged = directory / "missing-resource.artlab"
    shutil.copyfile(archive, damaged)
    with closing(sqlite3.connect(damaged)) as db:
        db.execute("DELETE FROM resource WHERE hash=?", (bytes.fromhex(dynamic["samples_sha256"]),))
        db.commit()
    try:
        history_inspect(damaged, stroke_step=strokes[2].seq)
    except ValueError as error:
        assert "resource" in str(error).lower(), error
    else:
        raise AssertionError("Missing stroke samples were not reported")
    assert list(frames(damaged)) == list(frames(archive))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    exe = parser.parse_args().exe.resolve(strict=True)
    directory = ROOT / "build/tests" / ("v7-brush-" + uuid4().hex[:10])
    print("Testing", exe, "in", directory, flush=True)
    expected, _ = paint(exe, None, seeded=True)
    for seeded in (True, False):
        target = directory / ("seeded" if seeded else "native")
        target.mkdir(parents=True)
        picture, ids = paint(exe, target, seeded=seeded)
        if seeded:
            assert picture == expected, "Enabling history changed the visible result"
        verify(target, ids, seeded=seeded)
    print("Verified engine and tablet strokes, seeds, shared resources, selection and damaged input.")


if __name__ == "__main__":
    main()
