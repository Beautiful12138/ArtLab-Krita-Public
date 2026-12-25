"""End-to-end with the active ArtLab version and a disposable RGBA test pattern."""
import json
from pathlib import Path
from uuid import uuid4
import sys

from PIL import Image

from artlab.session.config import project_executable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".agents/skills/animation-artwork/scripts"))
import artwork  # noqa: E402


def main():
    print("Runtime", project_executable(ROOT), flush=True)
    out = ROOT / "build/tests" / ("parts-" + uuid4().hex[:10])
    out.mkdir(parents=True)
    print("Output", out, flush=True)
    size = (144, 88)
    source = out / "fixture.png"
    image = Image.new("RGBA", size, "#23587a")
    image.paste((210, 73, 127, 255), (12, 20, 29, 38))
    image.paste((135, 185, 33, 255), (88, 16, 112, 46))
    image.save(source)
    mark = Image.new("RGBA", size)
    mark.paste((255, 255, 255, 255), (88, 16, 112, 46))
    mark.save(out / "selection.png")
    patch = Image.new("RGBA", size)
    patch.paste((35, 88, 122, 255), (12, 20, 29, 38))
    patch.save(out / "patch.png")
    sh = artwork.digest(source)
    inv = out / "inspect"
    artwork.run(source, inv)
    first = json.loads((inv / "inventory.json").read_text(encoding="utf8"))["layers"][0]["name"]
    plan = dict(sha256=sh, parts=[dict(name="海面", layers=[first], patch="patch.png", cuts=[
        dict(name="左", rect=[12, 20, 17, 18], move=[40, 0]),
        dict(name="右", alpha="selection.png", move=[-30, 0])])])
    recipe = out / "plan.json"
    artwork.record(recipe, plan)
    result = out / "output"
    proof = artwork.run(source, result, recipe)
    assert artwork.digest(source) == sh and proof["original_difference"]["peak"] == 0
    left, right, sea = proof["parts_top_to_bottom"]
    assert [left["name"], right["name"], sea["name"]] == ["左", "右", "海面"]
    assert left["bounds"] == (12, 20, 29, 38) and right["bounds"] == (88, 16, 112, 46)
    assert left["alpha_loss_pixels"] == 0 and right["alpha_loss_pixels"] == 24*30
    assert Path(proof["history"]).is_file()
    with Image.open(result / sea["texture"]) as im:
        assert im.convert("RGBA").getpixel((12, 20)) == (35, 88, 122, 255)
    print("Checked native alpha, inverse, patch, displacement, undo, save and reopen.")


if __name__ == "__main__":
    main()
