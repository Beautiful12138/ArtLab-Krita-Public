"""Verify a relocated release through its own executables, with no ArtLab imports."""

import argparse
import base64
from contextlib import contextmanager
from io import BytesIO
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
from tempfile import mkdtemp
from threading import Thread
from uuid import uuid4

from PIL import Image


def isolated_environment(work):
    windows = Path(os.environ["SystemRoot"])
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT",
                                            "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE") if key in os.environ}
    home = work / "user"
    env.update(PATH=os.pathsep.join([str(windows / "System32"), str(windows)]),
               USERPROFILE=str(home), HOME=str(home), HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):])
    for key, folder in {"LOCALAPPDATA": "AppData/Local", "APPDATA": "AppData/Roaming",
                        "TEMP": "Temp", "TMP": "Temp"}.items():
        (home / folder).mkdir(parents=True, exist_ok=True)
        env[key] = str(home / folder)
    return env


@contextmanager
def mcp(command, work, options, *, full=False, pixel=False, recording=False):
    """Use a single newline-delimited stdio connection. Bound every wait."""
    flags = ["--profile", "full"] if full else []
    if pixel:
        flags.append("--with-pixel")
    if recording:
        flags.append("--with-recording")
    with (work / "mcp.log").open("ab") as log:
        process = subprocess.Popen([*command, *flags], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=log, **options)
        replies = Queue()

        def reader():
            for line in process.stdout:
                replies.put(line)
            replies.put(None)

        Thread(target=reader, daemon=True).start()
        seq = 0

        def rpc(method, params, notify=False):
            nonlocal seq
            seq += 1
            msg = dict(jsonrpc="2.0", method=method, params=params)
            if not notify:
                msg["id"] = seq
            process.stdin.write((json.dumps(msg) + "\n").encode())
            process.stdin.flush()
            if notify:
                return
            try:
                line = replies.get(timeout=210)
            except Empty:
                raise TimeoutError(f"MCP did not answer {method}") from None
            if not line:
                raise RuntimeError(f"MCP closed during {method}, see {log.name}")
            reply = json.loads(line)
            assert reply.get("id") == seq and "result" in reply, str(reply)[:600]
            return reply["result"]

        def call(name, /, **args):
            result = rpc("tools/call", dict(name="krita_" + name, arguments=args))
            assert not result["isError"], (name, str(result)[:600])
            text, *images = result["content"]
            call.png = base64.b64decode(images[0]["data"]) if images else None
            return json.loads(text["text"])

        try:
            hello = rpc("initialize", dict(protocolVersion="2025-03-26", capabilities={},
                                           clientInfo=dict(name="portable", version="1")))
            rpc("notifications/initialized", {}, notify=True)
            tools = {row["name"] for row in rpc("tools/list", {})["tools"]}
            caps = hello["capabilities"]["experimental"]["artlab"]
            assert caps["tool_count"] == len(tools) == (72 if full else 61 + 5 * pixel + 6 * recording)
            assert {"krita_foreground", "krita_study_canvas", "krita_review_canvas", "krita_layer_filter_mask",
                    "krita_history_inspect", "krita_stroke_batch", "krita_history_branch", "krita_selection_alpha",
                    "krita_paint_sequence", "krita_selection_preview", "krita_selection_adjust",
                    "krita_selection_store", "krita_layer_fill", "krita_focus_canvas", "krita_layer_contribution",
                    "krita_feedback_details"} <= tools
            assert ("krita_pixel_fill" in tools) == (pixel or full)
            assert ("krita_record_start" in tools) == (recording or full)
            print("MCP", caps, flush=True)
            yield call
        finally:
            process.stdin.close()
            try:
                status = process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
            assert status == 0, (status, log.name)


def pixels(source):
    with Image.open(source, formats=["PNG"]) as image:
        return image.convert("RGBA").tobytes()


def exercise(work, cli, call, sid, example):
    def tool(name, /, **args):
        return call(name, session_id=sid, **args)

    def observe():
        tool("observe_canvas")
        return pixels(BytesIO(call.png))

    ping = tool("ping")
    caps = ping["artlab_capabilities"]
    assert caps["tile_history_version"] == 7 and caps["history_continuation"] and all(caps[k] for k in (
        "study", "filter_mask", "guarded_strokes", "guarded_operations", "study_layers", "selection_alpha",
        "mask_paint", "local_warp", "stroke_dynamics", "canvas_proof", "lasso", "canvas_focus", "stroke_feedback", "layer_contribution"))
    identity = cli("doctor", "--session-id", sid)["session"]
    assert identity["pid"] == ping["pid"] and identity["run_id"] == ping["run_id"]
    assert identity["artlab_capabilities"] == caps
    tool("doc_create", width=192, height=128, fill_color="#FFFFFF")
    history = tool("doc_info")["history"]
    archive = Path(history["path"])
    assert history["enabled"] and archive.resolve().is_relative_to(work), history
    curve = [dict(x=x, y=y) for x, y in [(24, 64), (68, 22), (112, 30), (164, 64),
                                         (118, 51), (72, 55), (24, 64)]]
    assert tool("selection_preview", view="mask", points=curve, curve="bezier")["candidate"]
    expected = pixels(BytesIO(call.png))
    output = work / "套索预览.png"
    cli("selection-preview", "--session-id", sid, "--points", json.dumps(curve), "--curve", "bezier",
        "--view", "mask", "--out-image", output)
    assert pixels(output) == expected and not tool("selection_info")["active"]
    layer = "墨迹"
    created = tool("layer_create", name=layer, placement="top")
    assert "layers" not in created and created["layer_count"] == len(tool("layer_list")["layers"])
    assert created["layer"]["uuid"] and created["layer"]["name"] == layer
    reference = tool("study_canvas", remember=True)["reference_id"]
    area = dict(x=12, y=10, width=60, height=54)
    key = tool("focus_canvas", action="set", regions=[area], summary_only=True)["focus_id"]
    pen = dict(preset_name="b) Basic-5 Size", color="#D34025")
    stroke = tool("stroke", target_layer=layer, feedback=True,
                  points=[dict(x=20, y=24), dict(x=162, y=95)], size=20, **pen)
    assert stroke["impact"]["visible"]["changed_pixels"] > 0
    watched = tool("focus_canvas", action="look", focus_id=key)
    assert call.png and watched["regions"][0]["changed_pixels"] > 0
    checked = tool("layer_contribution", layer_name=layer, crop_rect=area, summary_only=True)
    assert call.png is None and checked["changed_pixels"] == watched["regions"][0]["changed_pixels"]
    original = call("feedback_details", detail_id=checked["detail_id"])
    assert call.png is None and len(original["stack"]) == checked["stack_count"]
    assert original == tool("layer_contribution", layer_name=layer, crop_rect=area,
                            summary_only=True, include_details=True)
    assert tool("focus_canvas", action="clear", focus_id=key)["cleared"]
    current = cli("doc-info", "--session-id", sid)["history"]
    assert all(current[k] == history[k] for k in ("path", "enabled", "version", "session_id", "first_step"))
    assert current["queued_step"] > history["queued_step"] and current["committed_step"] <= current["queued_step"]
    marks = [dict(points=[dict(x=12 + i % 24 * 7, y=14 + i // 24 * 17)], size=4, **pen) for i in range(129)]
    plan = work / "试画.json"
    marks[-1]["feedback"] = True
    plan.write_text(json.dumps(dict(version=1, operations=[dict(target_layer=layer, strokes=marks)]),
                               ensure_ascii=False), encoding="utf-8")
    result = cli("paint", plan, "--session-id", sid)
    assert result["completed"] == 129 and result["batches"] == 2, result
    assert result["impacts"][0]["stroke_index"] == 128 and result["impacts"][0]["impact"]["available"]
    raw = observe()
    mask = tool("layer_filter_mask", name=layer, action="create", mask_name="Shift",
                scope="layer", effect="hsv", hue=120)["mask_uuid"]
    final = observe()
    assert raw != final
    views = [dict(source=k) for k in ("before", "current", "difference")]
    change = tool("study_canvas", compare_to=reference, views=views)
    assert change["changed_pixels"] > 0 and change["changed_bounds"]
    (work / "comparison.png").write_bytes(call.png)
    kra, png = work / "试画.kra", work / "试画.png"
    receipt = tool("doc_save", path=str(kra))["history_save"]
    assert receipt["queued"] and receipt["session_id"] == history["session_id"]
    tool("export", path=str(png))
    assert pixels(png) == final
    opts = dict(reference_path=str(png), compare_to=reference)
    sample = dict(start=dict(x=24, y=10), end=dict(x=24, y=50), channel="green")
    measured = tool("review_canvas", **opts, sections=[sample], response_mode="summary")
    level = measured["sections"][0]["levels"][0]
    assert call.png is None and level["reference"] == level["current"] and "before" in level
    visual = tool("review_canvas", **opts)
    names = [p["source"] for p in visual["panels"]]
    proof_png = call.png
    assert proof_png and names == ["reference", "previous", "current"] and "hotspots" not in visual
    detailed = tool("review_canvas", **opts, response_mode="analysis", panels=names)
    assert call.png == proof_png and detailed["hotspots"] == []
    stats = tool("review_canvas", **opts, response_mode="summary")
    assert call.png is None and stats["current"] == detailed["current"]
    review = tool("review_canvas", reference_path=str(png), compare_to=reference, summary_only=True)
    assert review == stats
    assert call.png is None and review["current"]["rgb_mae"] == 0 < review["previous"]["rgb_mae"]
    assert cli("review", "--reference-path", png, "--current-path", png, "--summary-only")["hotspots"] == []
    preview = cli("export-batch", work / "scaled", "--session-id", sid, "--sizes", "96")
    with Image.open(preview["files"][0]["path"]) as thumb:
        assert thumb.size == (96, 64)
        thumb.verify()
    tool("doc_close")
    report = cli("history-analyze", archive)
    assert report["complete"] and report["strokes"] == 130, report
    index = call("history_inspect", path=str(archive), method="layer.filter_mask")
    assert index["complete"] and len(index["events"]) == 1
    step = index["events"][0]["step"]
    frames = cli("history-export", archive, work / "阶段", "--steps", f"0,{step}", "--max-side", "192")
    assert frames["completed"] == 2
    assert pixels(frames["files"][-1]["path"]) == final
    process = cli("video-export", archive, work / "过程.mp4", "--fps", "30", "--no-show-cursor")
    assert process["verified"] and process["history_strokes"] == 130 and process["to_step"] == step, process
    assert process["native_projections"] >= 1 and process["reconstructed_intermediates"] > 0, process
    print("History MP4", process["decoded_frames"], "frames verified", flush=True)
    versions = cli("history-inspect", archive, "--versions")["versions"]
    assert versions[-1]["can_resume"] and versions[-1]["kra_sha256"] == [receipt["sha256"]]
    reopened = tool("doc_open", path=str(kra), continue_history=str(archive))["document"]["history"]
    assert reopened["first_step"] == step + 1 and reopened["session_id"] != history["session_id"]
    assert observe() == final
    tool("doc_close")
    latest = call("history_inspect", path=str(archive), versions=True)["versions"][-1]
    assert latest["method"] == "session.begin" and latest["can_resume"] and latest["parent_step"] == step
    # Independent copies, real PNG transport and selection in the bundled client.
    forks = work / "候选"
    cli("history-branch", archive, forks, "--history-step", "2")
    pair = call("history_branch", action="compare", path=str(forks), candidates=["A", "B"], differences=True)
    assert call.png and pair["changes"]["B"]["changed_pixels"] == 0
    selected = cli("history-branch", forks, "--action", "select", "--candidate", "B",
                   "--review-id", pair["review_id"])["current"]
    assert Path(selected["kra"]).read_bytes() == (forks / "B.kra").read_bytes()
    assert call("history_branch", action="list", path=str(forks))["current"] == selected
    print("Verified bundled branch comparison and master selection", flush=True)
    for source, options in [(kra, []), (archive, ["--history-step", str(step)])]:
        cli("doc-open", source, "--session-id", sid, *options)
        assert observe() == final, source
        tool("layer_filter_mask", name=layer, action="visibility", mask_uuid=mask, visible=False)
        assert observe() == raw, source
        tool("doc_close", force=True)
    # A user can follow the distributed Skill without downloading any source files.
    tool("doc_create", width=192, height=128)
    actions = json.loads(example.with_name("sequence.json").read_text(encoding="utf-8"))
    review = tool("paint_sequence", operations=actions)
    assert review["reviewed"] and review["strokes_completed"] == 4 and call.png
    assert [panel["layers"] for panel in review["canvas"]["panels"]] == [["Base", "A"], ["Base", "B"]]
    baseline = observe()
    proof = tool("brush_preview", **json.loads(example.with_name("proof.json").read_text(encoding="utf-8")))
    assert call.png and len(proof["panels"]) == 4 and observe() == baseline
    changes = [dict(layer_name="A", visible=True), dict(layer_name="B", opacity=0)]
    combined = tool("review_canvas", reference_path=str(png),
                    layer_views=[dict(layers=["Base", "A"]), dict(overrides=changes)])
    isolated, temporary = combined["panels"][-2:]
    assert caps["study_overrides"] and isolated["layers"] == ["Base", "A"] and temporary["overrides"] == changes
    with Image.open(BytesIO(call.png)) as board:
        for panel in (isolated, temporary):
            rect = panel["rect"]
            assert board.getpixel((rect["x"] + 96, rect["y"] + 64))[:3] == (242, 163, 68)
    assert observe() == baseline
    tool("selection_alpha", name="Base")
    veil = tool("layer_mask", action="create", name="B", mask_name="Veil")["mask_uuid"]
    tool("selection_clear")
    tool("layer_mask", action="paint", name="B", mask_uuid=veil, size=16, value=0, points=[dict(x=96, y=64)])
    tool("layer_mask", action="observe", name="B", mask_uuid=veil)
    assert call.png and observe() != baseline
    warped = tool("layer_transform", name="Base", scope="layer", new_name="Bent", group_name="Works",
                  pushes=[dict(x=80, y=51, dx=0, dy=7, radius=22)])
    assert warped["warp"]["source_uuid"] == warped["source_uuid"]
    tool("doc_close", force=True)
    tool("doc_create", width=320, height=200)
    tool("layer_create", name="Ink", placement="top")
    blank = observe()
    recording = work / "录制"
    cli("record-start", recording, "--session-id", sid)
    assert cli("paint", example, "--session-id", sid)["completed"] == 2
    cli("record-stop", "--session-id", sid)
    assert observe() != blank
    tool("doc_close", force=True)
    for profile, fmt in (("universal", "yuv420p"), ("archival_rgb", "gbrp")):
        video = cli("video-export", recording, work / (profile + ".mp4"),
                    "--codec-profile", profile, "--timing-mode", "fixed_rate", "--framing", "tight",
                    "--intro-hold-s", "0", "--outro-hold-s", "0", "--verify")
        assert video["verified"] and video["pix_fmt"] == fmt and video["decode_exit"] == 0
        assert video["decoded_frames"] == video["frames"] > 0
        print("Video", profile, fmt, video["frames"], "frames verified", flush=True)
    return dict(strokes=report["strokes"], step=step, changed_pixels=change["changed_pixels"],
                history=str(archive), kra=str(kra), png=str(png))


def main(package):
    work = Path(mkdtemp(prefix="ArtLab 019 ")).resolve()
    print("Portable release", package, "working directory", work, flush=True)
    instance = "portable-" + uuid4().hex
    sid = "verify"
    options = dict(cwd=work, env=isolated_environment(work), creationflags=subprocess.CREATE_NO_WINDOW)
    flags = ["--instance-id", instance, "--timeout", "120"]
    binary = package / "bin"

    def cli(*args):
        result = subprocess.run([binary / "artlab-krita.exe", *flags, *args], capture_output=True,
                                stdin=subprocess.DEVNULL, timeout=240, **options)
        if result.returncode:
            error = result.stderr[-1200:].decode("utf-8", "replace")
            raise RuntimeError(f"{args[0]} failed ({result.returncode}) {error}")
        return json.loads(result.stdout)

    info = cli("doctor")
    assert info["ok"] and Path(info["executable"]).samefile(binary / "krita.exe"), info
    assert package.name.endswith(info["source_commit"][:12])
    assert Path(info["bundled_skill"]).samefile(package / "skills/artlab-paint/SKILL.md")
    assert set(info["cli_only"]) == {"paint", "history-analyze", "history-export", "export-batch", "doctor", "archive"}
    # feedback_details reads one MCP connection's memory and has no CLI equivalent.
    assert info["cli_commands"] == 77
    assert info["mcp_catalog"]["full"] == info["cli_commands"] - len(info["cli_only"]) + 1
    command = [binary / "artlab-krita-mcp.exe", *flags]
    with mcp([binary / "artlab-krita.exe", "mcp", *flags], work, options, full=True):
        pass
    with mcp(command, work, options, pixel=True):
        pass
    with mcp(command, work, options, recording=True):
        pass
    with mcp(command, work, options) as call:
        launched = call("launch", session_id=sid, startup_timeout=180, qpa_platform="offscreen")
        assert launched["launched"] and launched["instance_id"] == f"{instance}-{sid}", launched
        report = None
        try:
            report = exercise(work, cli, call, sid, package / "skills/artlab-paint/examples/ink.json")
        finally:
            # On failure, only discard edits in our own disposable process.
            current = call("ping", session_id=sid)
            if current["run_id"] != launched["run_id"] or current["pid"] != launched["pid"]:
                raise RuntimeError("The disposable instance changed before shutdown")
            call("shutdown", session_id=sid, force=report is None)
    (work / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Portable client OK", report, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    main(parser.parse_args().package.resolve(strict=True))
