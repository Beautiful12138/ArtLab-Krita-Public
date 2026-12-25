"""Disposable native acceptance of joint review and editable KRA forks."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from tests.foreground import ROOT
from tests.sequence import OPS
from tests.study import SIZE, decode, panels
from tests.tile_history import DEV, session


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def run(exe):
    root = ROOT / "build/tests" / ("fork-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print(exe.resolve(), root, flush=True)
    with session(exe, root) as k:
        sid = k.launch["session_id"]
        k.call("doc_create", **SIZE)
        start = k.call("study_canvas", remember=True)["reference_id"]
        k.call("paint_sequence", session_id=sid, operations=OPS)
        k.call("observe_canvas")
        baseline = decode(k.images[0])
        ref = root / "source.png"
        ref.write_bytes(k.images[0])
        before = k.call("doc_info")
        archive = Path(before["history"]["path"])
        area = dict(x=32, y=16, width=128, height=96)
        opts = dict(reference_path=str(ref), crop_rect=area, compare_to=start,
                    panels=["reference", "current", "previous"],
                    layer_views=[dict(layers=["Base", "A"]), dict(layers=["Base"], mode="alpha"),
                                 dict(layers=["Base"], mode="impact")])
        result = k.call("review_canvas", session_id=sid, **opts)
        (root / "review.png").write_bytes(k.images[0])
        orig, now, old, alt, alpha, delta = panels(result, k.images[0])
        assert orig == now and orig != old and orig != alt
        assert now.getpixel((64, 48))[:3] == (83, 219, 204)
        assert alt.getpixel((64, 48))[:3] == (242, 163, 68)
        assert alpha.getpixel((64, 8))[:3] == (128,)*3
        assert delta.getpixel((64, 48))[:3] == (19, 131, 84)
        assert before == k.call("doc_info")
        k.call("layer_create", name="Later")
        k.call("doc_close", force=True)
        parent = digest(archive)
        dest = root / "方案"
        reply = k.call("history_branch", path=str(archive), history_step=10, directory=str(dest),
                       variants=2, exe=str(exe))
        assert json.loads((dest/"branch.json").read_text(encoding="utf-8"))["history_step"] == 10
        assert decode((dest/"start.png").read_bytes()) == baseline
        assert digest(dest/"A.kra") == digest(dest/"B.kra") == reply["initial_sha256"]
        histories = set()
        for variant in ("A", "B"):
            k.call("doc_open", path=str(dest/f"{variant}.kra"))
            info = k.call("doc_info")
            histories.add(info["history"]["path"])
            names = {layer["name"] for layer in info["layers"]}
            assert {"Base", "A", "B"} <= names and "Later" not in names and "JustA" not in names
            k.call("observe_canvas")
            assert baseline == decode(k.images[0])
            if variant == "A":
                k.call("layer_create", name="JustA")
                k.call("layer_update", name="B", visible=False)
                k.call("observe_canvas")
                assert baseline != decode(k.images[0])
                k.call("doc_save", path=str(dest/"A-edited.kra"))
            k.call("doc_close", force=True)
        assert len(histories) == 2 and str(archive) not in histories
        assert digest(archive) == parent and digest(dest/"B.kra") == reply["initial_sha256"]
        print("Aligned 6-panel review, hidden layer, soft alpha, impact, KRA fork and independent histories OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    run(parser.parse_args().exe.resolve())
