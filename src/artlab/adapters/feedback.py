"""Connection-local expansion of read-only MCP feedback, after image separation."""

import json
from threading import Lock
from uuid import uuid4
import zlib


def _layers(report):
    if (not isinstance(report["stack"], list) or "stack_count" in report
            or not all(isinstance(item, dict) for item in report.get("samples", []))):
        raise ValueError("Unexpected layer contribution format")
    short = report.copy()
    short["stack_count"] = len(short.pop("stack"))
    if "samples" in short:
        short["samples"] = [{k: v for k, v in sample.items() if k != "stack"} for sample in report["samples"]]
    return short


def _source(source):
    short = source.copy()
    edges, runs = short.pop("edges"), short.pop("runs")
    # Never choose a candidate on behalf of the painter.
    if not source["ambiguous"] and not source["truncated"]:
        if source["edge_count"] == 1:
            short.update(edges[0])
        elif source["edge_count"] == 2:
            short.update(runs[0])
    return short


def _sections(report):
    sections = []
    for section in report["sections"]:
        levels = []
        for level in section["levels"]:
            sources = {k: _source(level[k]) for k in ("current", "reference", "before") if k in level}
            levels.append(level | sources)
        sections.append(section | {"levels": levels})
    return report | {"sections": sections}


class ObservationDetails:
    """Keep issued IDs valid until disconnect. Fall back to full text when full."""

    def __init__(self, budget=32 * 1024 * 1024):
        self._lock = Lock()
        self._remaining = budget
        self._reports = {}

    def compact(self, name, text):
        try:
            report = json.loads(text)
            if not isinstance(report, dict) or "detail_id" in report:
                return text
            if name == "krita_layer_contribution":
                short = _layers(report)
            elif name == "krita_review_canvas":
                short = _sections(report)
            else:
                return text
            key = uuid4().hex
            encoded = json.dumps({"detail_id": key, **short}, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            if len(encoded) >= len(text):
                return text
            data = zlib.compress(text.encode("utf-8"), level=1)
            charge = len(data) + 256  # reserve space for the key and mapping entry
            with self._lock:
                if charge > self._remaining or key in self._reports:
                    return text
                self._reports[key] = data
                self._remaining -= charge
            return encoded
        except (KeyError, IndexError, TypeError, ValueError, MemoryError, OSError, zlib.error):
            # A new response shape or a cache failure must not lose a successful observation.
            return text

    def read(self, key):
        with self._lock:
            data = self._reports.get(key)
        if data is None:
            raise ValueError("Unknown detail_id on this MCP connection")
        return zlib.decompress(data).decode("utf-8")

    def close(self):
        with self._lock:
            self._reports.clear()
            self._remaining = 0
