"""Local SAM 2.1 prompts -> full-canvas alpha carriers. Never edits the input or a KRA."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from time import perf_counter

from PIL import Image

MODELS = Path.home() / ".cache" / "artlab" / "segmentation"


def prompts(size, crop, box, include, exclude):
    """All user coordinates, even when cropping, are original-canvas coordinates."""
    w, h = size
    x, y, r, b = crop or (0, 0, w, h)
    if not (0 <= x < r <= w and 0 <= y < b <= h):
        raise ValueError("Crop exceeds canvas")
    options = {}
    if box:
        l, t, right, bottom = box
        if not (x <= l < right <= r and y <= t < bottom <= b):
            raise ValueError("Box exceeds crop")
        options["input_boxes"] = [[[l - x, t - y, right - x, bottom - y]]]
    if not box and not include:
        raise ValueError("Provide --box or at least one --yes point")
    points = include + exclude
    if points:
        if not all(x <= i < r and y <= j < b for i, j in points):
            raise ValueError("Point outside crop")
        options["input_points"] = [[[[i - x, j - y] for i, j in points]]]
        options["input_labels"] = [[[1] * len(include) + [0] * len(exclude)]]
    return (x, y, r, b), options


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("image", type=Path)
    p.add_argument("--out", required=True, type=Path, help="New directory")
    p.add_argument("--models", type=Path, default=MODELS)
    p.add_argument("--size", choices=["small", "large"], default="small")
    p.add_argument("--device", choices=["cpu", "cuda", "auto"], default="auto")
    for key in ("box", "crop"):
        p.add_argument("--" + key, type=int, nargs=4, metavar=("L", "T", "R", "B"))
    for key in ("yes", "no"):
        p.add_argument("--" + key, action="append", type=int, nargs=2, default=[], metavar=("X", "Y"))
    a = p.parse_args()
    directory = a.models / ("sam2.1-hiera-" + a.size)
    if not (directory / "model.safetensors").is_file():
        p.error(f"Missing weights in {directory}. See models.ps1")
    if a.out.exists():
        p.error("Choose a new output directory")
    with Image.open(a.image) as src:
        if src.format != "PNG" or getattr(src, "is_animated", False):
            p.error("Use a static full-canvas PNG exported by Krita")
        area, opts = prompts(src.size, a.crop, a.box, a.yes, a.no)
        size = src.size
        cropped = src.crop(area).convert("RGBA")
    rgb = Image.new("RGB", cropped.size, "#808080")
    rgb.paste(cropped, mask=cropped.getchannel("A"))
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    import torch
    from transformers import Sam2Config, Sam2Model, Sam2Processor

    device = ("cuda" if torch.cuda.is_available() else "cpu") if a.device == "auto" else a.device
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    start = perf_counter()
    # Meta distributes the shared image encoder/decoder in a video checkpoint.
    # Instantiate only its image modules and check that no image tensors were skipped.
    cfg = json.loads((directory / "config.json").read_text(encoding="utf8"))
    config = Sam2Config(**{key: cfg[key] for key in ("vision_config", "prompt_encoder_config", "mask_decoder_config")})
    model, loading = Sam2Model.from_pretrained(directory, config=config, local_files_only=True,
                                               use_safetensors=True, output_loading_info=True)
    if loading["missing_keys"] or loading["mismatched_keys"]:
        raise RuntimeError("Incomplete SAM image weights")
    model.to(device).eval()
    processor = Sam2Processor.from_pretrained(directory, local_files_only=True)
    batch = processor(images=rgb, return_tensors="pt", **opts)
    with torch.inference_mode():
        pred = model(**batch.to(device), multimask_output=True)
        masks = processor.post_process_masks(pred.pred_masks.cpu(), [[cropped.height, cropped.width]])[0][0]
        scores = pred.iou_scores.cpu()[0, 0].tolist()
    elapsed = perf_counter() - start
    report = dict(source=a.image.name, sha256=hashlib.sha256(a.image.read_bytes()).hexdigest(),
                  size=size, model=directory.name, device=device, seconds=round(elapsed, 3),
                  peak_allocated_MiB=round(torch.cuda.max_memory_allocated() / 2**20) if device == "cuda" else None,
                  crop=area, box=a.box, include=a.yes, exclude=a.no, candidates=[])
    a.out.mkdir(parents=True)
    for rank, idx in enumerate(sorted(range(len(scores)), key=scores.__getitem__, reverse=True), 1):
        local = Image.fromarray(masks[idx].numpy().astype("uint8") * 255)
        if local.size != cropped.size:
            raise RuntimeError("Mask coordinates differ from crop")
        alpha = Image.new("L", size)
        alpha.paste(local, area[:2])
        name = f"mask-{rank}.png"
        carrier = Image.new("RGBA", size, "white")
        carrier.putalpha(alpha)
        carrier.save(a.out / name)
        report["candidates"].append(dict(file=name, predicted_iou=round(scores[idx], 5),
                                         bounds=alpha.getbbox(), pixels=alpha.histogram()[255]))
    summary = json.dumps(report, indent=2, ensure_ascii=False)
    (a.out / "candidates.json").write_text(summary, encoding="utf8")
    print(summary)


if __name__ == "__main__":
    main()
