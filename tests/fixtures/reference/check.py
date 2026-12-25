"""Check shared parameter constraints only when running the optional reference suite."""

import json
from pathlib import Path

from artlab.protocol.models import METHODS


def constraints(value):
    if isinstance(value, dict):
        return {key: constraints(v) for key, v in value.items() if key != "default"}
    if isinstance(value, list):
        return [constraints(v) for v in value]
    return value


def check_common_methods():
    content = Path(__file__).with_name("KisAgentMethodSchemas.inc").read_text(encoding="utf-8")
    reference = json.loads(content.split('R"schema(', 1)[1].split(')schema"', 1)[0])
    common = METHODS.keys() & reference["methods"].keys()
    assert len(common) == 39, sorted(common)
    for name in sorted(common):
        method = reference["methods"][name]
        fields = {k: reference["types"][v] for k, v in method["fields"].items()
                  if k not in ("agent_id", "canvas_id")}
        if name == "window.set_preview_visible":
            assert "normal" in fields["preview_mode"]["enum"]
            fields["preview_mode"] = {"type": "string", "enum": ["normal"]}
        schema = METHODS[name].schema
        assert set(method["required"]) == set(schema["required"]), name
        assert constraints(fields) == constraints(schema["properties"]), name
    print(f"Shared drawing contracts matched: {len(common)}")


if __name__ == "__main__":
    check_common_methods()
