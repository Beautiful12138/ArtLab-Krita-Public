"""Exercise the study guide's own scripts in an isolated work folder, without Krita."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from PIL import Image


SKILL = Path(__file__).resolve().parents[2] / ".agents/skills/reference-study"


def snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8-sig")


def subject(**kwargs):
    return dict(name="交界处的轮廓", evidence="两端是连续的弧。", box=[50, 37, 4, 8],
                confidence="clear") | kwargs


class StudyTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.script = copytree(SKILL, root / "portable skill") / "scripts/study.py"
        self.work = root / "画稿 一"
        self.source = self.work / "reference" / "原图.png"
        self.source.parent.mkdir(parents=True)
        (self.work / "history").mkdir()
        (self.work / "history/001.artlab").write_bytes(b"keep")
        (self.work / "study.md").write_bytes(b"handwritten")
        self.size = (103, 79)
        Image.new("RGB", self.size, "#0e1116").save(self.source)

    def run_tool(self, command, *args, error=False):
        result = subprocess.run([sys.executable, "-IB", "-X", "utf8", self.script, command, self.source, *args],
                                cwd=self.work, capture_output=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 2 if error else 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if error:
            self.assertFalse(result.stdout)
            return
        return json.loads(result.stdout)

    def scan(self, *flags):
        info = self.run_tool("scan", "--project", self.work, *flags)
        run = Path(info["folder"])
        self.assertEqual(run.parent, self.work / "analysis")
        self.assertEqual(info["source"]["sha256"], sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(info["unread"], list(read(run / "review.json")["tiles"]))
        return run

    def check_links(self, index, root):
        for link in re.findall(r"\]\(([^)]+)\)", index.read_text(encoding="utf-8")):
            target = (index.parent / link).resolve(strict=True)
            self.assertTrue(target.is_relative_to(root))
            if target.suffix == ".png":
                with Image.open(target) as im:
                    im.verify()

    def test_odd_dimensions_complete_unique_cores_and_overlapping_views(self):
        before = snapshot(self.work)
        run = self.scan("--grid", "3", "2")
        self.check_links(run / "index.md", run)
        records = read(run / "manifest.json")["tiles"]
        self.assertEqual(list(records), ["A1", "A2", "A3", "B1", "B2", "B3"])
        covered = set()
        for key, tile in records.items():
            x, y, w, h = tile["core"]
            a, b, u, v = tile["view"]
            self.assertTrue(0 <= a <= x < x+w <= a+u <= self.size[0])
            self.assertTrue(0 <= b <= y < y+h <= b+v <= self.size[1])
            self.assertGreater(u*v, w*h)
            with Image.open(run / f"tiles/{key}.png") as im:
                self.assertEqual(im.size, (u, v))
            core = {(i, j) for i in range(x, x+w) for j in range(y, y+h)}
            self.assertTrue(covered.isdisjoint(core))
            covered.update(core)
        self.assertEqual(len(covered), self.size[0]*self.size[1])
        saved = snapshot(self.work)
        empty = self.run_tool("audit", run)
        self.assertEqual(snapshot(self.work), saved)
        self.assertEqual(empty["unread"], list(records))
        self.assertFalse(empty["whole_read"])
        self.assertEqual(empty["objects"], 0)
        self.assertNotEqual(self.scan(), run)
        current = snapshot(self.work)
        self.assertEqual({p: data for p, data in current.items() if p.parts[0] != "analysis"}, before)
        self.assertEqual({p: current[p] for p in saved}, saved)

    def test_exif_alpha_tiny_image_and_dark_signal(self):
        sample = Image.new("RGBA", (31, 15), (10, 10, 10, 255))
        sample.putpixel((0, 0), (120, 50, 0, 0))
        sample.putpixel((14, 8), (20, 20, 20, 255))
        exif = Image.Exif()
        exif[274] = 6
        sample.save(self.source, exif=exif)
        run = self.scan()
        with Image.open(run / "tiles/A1.png") as im:
            self.assertEqual(im.size, (15, 31))
            self.assertEqual(im.getpixel((14, 0)), (255, 255, 255))
            self.assertEqual(im.getpixel((6, 14)), (20, 20, 20))
        with Image.open(run / "tiles/A1-study.png") as panel:
            self.assertEqual(panel.getpixel((6, 26+14)), (20, 20, 20))
            right = panel.width // 2
            self.assertGreater(panel.getpixel((right+6, 26+14))[0], 20)
            y = panel.height // 2 + 26 + 14
            self.assertGreater(panel.getpixel((right+6, y))[0] - panel.getpixel((right+7, y))[0], 10)
        Image.new("L", (1, 1), 0).save(self.source)
        single = self.scan()
        self.assertEqual(read(single / "manifest.json")["tiles"]["A1"]["view"], [0, 0, 1, 1])

    def test_notes_drive_coverage_and_crossing_does_not_claim_neighbour(self):
        run = self.scan("--grid", "2", "2", "--margin", "0.3")
        notes = read(run / "review.json")
        notes["whole"] = "暗面有几道弧，往左消失。"
        notes["tiles"].update(A1="左侧暗部的弧形横过边界。", B2="  ")
        notes["objects"] = {
            "ARC": subject(confidence="open", check="回看弧线右端。"),
            "EDGE": subject(box=[0, 0, 51, 39], plan="先保住空隙。", layers=["旧名称"]),
        }
        write(run / "review.json", notes)
        report = self.run_tool("audit", run, "--report")
        self.assertTrue(report["whole_read"])
        self.assertEqual(report["unread"], ["A2", "B1", "B2"])
        self.assertEqual(report["uncertain"], ["ARC"])
        self.assertEqual(report["unassigned"], ["ARC"])
        self.assertEqual(report["unplanned"], ["ARC"])
        self.assertEqual(report["tiles_by_object"]["ARC"], ["A1", "A2", "B1", "B2"])
        self.assertEqual(report["tiles_by_object"]["EDGE"], ["A1"])
        self.assertEqual(report["results"]["unreviewed"], ["ARC", "EDGE"])
        index = Path(report["report"])
        self.check_links(index, run)
        self.assertFalse((index.parent / "compare-ARC.png").exists())
        frozen = snapshot(index.parent)
        notes["tiles"]["A2"] = "右端接入窄缝。"
        write(run / "review.json", notes)
        new = self.run_tool("audit", run, "--report")
        self.assertNotEqual(new["report"], report["report"])
        self.assertEqual(snapshot(index.parent), frozen)
        self.assertEqual(new["unread"], ["B1", "B2"])

    def test_saved_kra_compared_by_content_and_exact_layer_names(self):
        draft = self.work / "main.kra"
        data = BytesIO()
        Image.new("RGB", self.size, (14, 17, 22)).save(data, format="PNG")
        xml = """<DOC xmlns="urn:krita"><layers><layer name="组"><layers>
                 <layer name="远景"/><layer name="山"/></layers></layer>
                 <layer name="山"/></layers></DOC>"""
        with ZipFile(draft, "w") as kra:
            kra.writestr("maindoc.xml", xml.encode())
            kra.writestr("mergedimage.png", data.getvalue())
        run = self.scan()
        digest = sha256(draft.read_bytes()).hexdigest()
        notes = read(run / "review.json")
        for status in ("missing", "present", "intentional", "partial"):
            notes["objects"][status.upper()] = subject(
                layers=["组", "远景"], review=dict(sha256=digest, status=status, note="判读依据"))
        notes["objects"]["WAIT"] = subject(layers=["山", "改名前"])
        write(run / "review.json", notes)
        files = snapshot(self.work)
        audit = self.run_tool("audit", run, "--draft", draft, "--report")
        self.assertEqual(audit["draft_sha256"], digest)
        self.assertTrue(audit["layer_names_checked"])
        self.assertEqual(audit["layer_issues"], {"WAIT": {"山": 2, "改名前": 0}})
        for status in ("missing", "present", "intentional", "partial"):
            self.assertEqual(audit["results"][status], [status.upper()])
        self.assertEqual(audit["results"]["unreviewed"], ["WAIT"])
        report = Path(audit["report"])
        self.check_links(report, run)
        self.assertTrue((report.parent / "whole-pair.png").exists())
        with Image.open(report.parent / "compare-WAIT.png") as pair:
            for y in (26, 26 + pair.height//2):
                self.assertEqual(pair.getpixel((0, y)), pair.getpixel((pair.width//2, y)))
        self.assertEqual({path: (self.work/path).read_bytes() for path in files}, files)
        previous = self.run_tool("audit", run)
        self.assertEqual(len(previous["results"]["unverified"]), 4)
        with ZipFile(draft, "a") as kra:
            kra.writestr("new-version", b"revised")
        updated = self.run_tool("audit", run, "--draft", draft, "--report")
        self.assertEqual(len(updated["results"]["stale"]), 4)
        self.assertEqual(updated["results"]["present"], [])
        self.assertIn("旧记录", Path(updated["report"]).read_text(encoding="utf-8"))

    def test_portable_run_and_mismatched_inputs(self):
        first = self.scan()
        other = self.scan("--grid", "2", "2")
        moved = copytree(first, self.work.parent / "new 演练" / "analysis" / first.name)
        draft = self.work / "preview.png"
        Image.new("RGB", self.size, "blue").save(draft)
        info = self.run_tool("audit", moved, "--draft", draft)
        self.assertFalse(info["layer_names_checked"])
        self.assertEqual(info["unread"], ["A1"])
        (moved / "tiles/A1-study.png").unlink()
        incomplete = self.run_tool("audit", moved, "--report")
        self.assertEqual(incomplete["missing_views"], ["tiles/A1-study.png"])
        self.check_links(Path(incomplete["report"]), moved)
        before = snapshot(moved)
        Image.new("RGB", (79, 103)).save(draft)
        broken = self.work / "broken.kra"
        with ZipFile(broken, "w") as kra:
            kra.writestr("maindoc.xml", "<DOC/>")
        for bad in (self.source, draft, broken):
            self.run_tool("audit", moved, "--draft", bad, "--report", error=True)
        write(other / "review.json", read(first / "review.json"))
        self.run_tool("audit", other, "--report", error=True)
        Image.new("RGB", self.size, "blue").save(self.source)
        self.run_tool("audit", moved, "--report", error=True)
        self.assertEqual(snapshot(moved), before)

    def test_reject_malformed_notes_before_export(self):
        run = self.scan()
        notes = read(run / "review.json")
        for key, item in [
            ("../OUT", subject()), ("BAD", subject(box=[-1, 0, 1, 2])),
            ("BAD", subject(box=[1, 1, 103, 3])), ("BAD", subject(confidence="likely")),
            ("BAD", subject(evidence=" ")), ("BAD", subject(layers="not a list")),
            ("BAD", subject(review=dict(status="present", sha256="none", note="待复核"))),
        ]:
            with self.subTest(key=key, item=item):
                write(run / "review.json", notes | {"objects": {key: item}})
                self.run_tool("audit", run, "--report", error=True)
        write(run / "review.json", notes | {"tiles": {}})
        self.run_tool("audit", run, "--report", error=True)
        duplicate = json.dumps(notes | {"objects": {"P": subject()}}).replace('"P":', '"P": {}, "P":')
        (run / "review.json").write_text(duplicate, encoding="utf-8")
        self.run_tool("audit", run, "--report", error=True)
        self.assertFalse(list(run.glob("report-*")))

    def test_reject_unsafe_locations_and_grid(self):
        before = snapshot(self.work)
        for target in (self.source.parent, self.work / "history", self.work / "nonexistent"):
            self.run_tool("scan", "--project", target, error=True)
            self.assertFalse((target / "analysis").exists())
        for flags in (("--grid", "0", "1"), ("--grid", "1", "80"), ("--margin", "nan")):
            self.run_tool("scan", "--project", self.work, *flags, error=True)
        self.assertFalse((self.work / "analysis").exists())
        self.assertEqual(snapshot(self.work), before)
        run = self.scan()
        unsafe = copytree(run, self.work / "history" / "analysis" / run.name)
        self.run_tool("audit", unsafe, "--report", error=True)
        self.assertFalse(list(unsafe.glob("report-*")))

    def test_linked_analysis_cannot_redirect_output(self):
        target = self.work / "history"
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(target), str(self.work / "analysis"))
        else:
            (self.work / "analysis").symlink_to(target, target_is_directory=True)
        self.run_tool("scan", "--project", self.work, error=True)
        self.assertEqual(list(target.iterdir()), [target / "001.artlab"])
