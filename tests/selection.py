"""Check native schema, then actual mask clipping and history on a fresh MCP session."""
from pathlib import Path
import sys,json,io,time
from PIL import Image
root=Path(__file__).resolve().parents[1]
from session import Krita
from unittest.mock import patch
from artlab.session.config import Config, project_executable
from artlab.protocol.messages import RpcError
from artlab.protocol.transport import JsonRpcClient
from artlab.protocol.catalog import MCP_TOOLS
from artlab.protocol.models import METHODS
from artlab.recording.bundle import RecordingBundle
def constraints(s):
    if isinstance(s,dict):return {k:constraints(v) for k,v in s.items() if k!='default'}
    if isinstance(s,list):return [constraints(v) for v in s]
    return s
raw=(root/'src/artlab/native/service/KisAgentMethodSchemas.inc').read_text()
spec=json.loads(raw[raw.index('{'):raw.rindex('}')+1])
assert spec['methods'].keys()==METHODS.keys()
for name,rule in spec['methods'].items():
    schema=METHODS[name].schema
    assert constraints(schema['properties'])==constraints({k:spec['types'][v] for k,v in rule['fields'].items()}),name
    assert set(schema['required'])==set(rule['required']),name
print('Contract matches:',len(METHODS),'methods')
if '--schema' in sys.argv:sys.exit()
exe=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else project_executable(root)
rect=dict(x=37,y=21,width=62,height=36)
with Krita(exe,'selection-test') as k:
    call=k.call
    assert {t["name"] for t in k.tools}==MCP_TOOLS.keys()
    client = JsonRpcClient(Config.load(k.instance, endpoint="pipe://krita-agent-" + k.instance))
    # Send invalid frames directly so rejection is checked in Krita as well as in the client.
    retired = [
        ("collab.status", {}, -32601),
        ("review.list", {}, -32601),
        ("agent.ping", {"agent_id": "old"}, -32602),
        ("document.info", {"canvas_id": "old"}, -32602),
        ("window.set_preview_visible", {"visible": False, "preview_mode": "webui"}, -32602),
        ("selection.polygon", {"points": [{"x": 0, "y": 0}] * 4097}, -32602),
        ("selection.info", {"samples": [{"x": 0, "y": 0}] * 257}, -32602),
        ("selection.alpha", {}, -32602),
        ("selection.alpha", {"name": "Ink", "expected_document_generation": 1}, -32602),
        ("selection.alpha", {"name": "Ink", "expected_layer_uuid": "{12345678-abcd-abcd-abcd-123456789abc}"}, -32602),
        ("canvas.study", {"views": [{"layers": ["A", "A"]}]}, -32602),
        ("canvas.study", {"views": [{"layers": ["A"]}], "layer_name": "B"}, -32602),
        ("canvas.study", {"views": [{"layers": ["A"], "source": "before"}], "compare_to": "a"*32}, -32602),
        ("selection.feather", {"radius": 129}, -32602),
        ("layer.mask", {"name": "Ink", "action": "replace", "mask_name": "Wrong"}, -32602),
        ("layer.clip", {"name": "Ink", "group_name": "Same", "new_name": "Same"}, -32602),
        ("layer.transform", {"scope": "layer", "dx": 6}, -32602),
        ("layer.transform", {"name": "Ink", "scope": "layer", "scale_x": 0}, -32602),
        ("layer.transform", {"name": "Ink", "scope": "layer", "angle": 20,
                             "corners": [{"x": 1, "y": 2}] * 4}, -32602),
        ("canvas.histogram", {"bins": 32}, -32602),
        ("canvas.study", {"views": [{"source": "before"}]}, -32602),
        ("canvas.study", {"views": [{"focus_changes": True}]}, -32602),
        ("canvas.study", {"compare_to": "a" * 32, "views": [{"crop_rect": rect, "focus_changes": True}]}, -32602),
        ("canvas.study", {"views": [{"mode": "color"}] * 7}, -32602),
        ("canvas.study", {"views": [{"view_scale": 17}]}, -32602),
        ("canvas.study", {"compare_to": "not-a-reference"}, -32602),
        ("layer.filter", {"scope": "layer", "effect": "hsv", "hue": 20}, -32602),
        ("document.open", {"path": "wrong.kra", "history_allow_incomplete": True}, -32602),
        ("layer.filter_mask", {"name": "Ink", "action": "create", "mask_name": "L",
                               "scope": "layer", "effect": "gaussian_blur"}, -32602),
        ("layer.filter_mask", {"name": "Ink", "action": "update", "mask_uuid": "{12345678-1234-1234-1234-123456789abc}",
                               "scope": "layer", "effect": "gaussian_blur", "radius": 2}, -32602),
        ("layer.filter_mask", {"name": "Ink", "action": "visibility", "mask_uuid": "{12345678-1234-1234-1234-123456789abc}"}, -32602),
        ("layer.filter", {"name": "Ink", "scope": "layer", "effect": "levels",
                          "input_black": 0.7, "input_white": 0.4}, -32602),
        ("layer.filter", {"name": "Ink", "scope": "layer", "effect": "curves",
                          "points": [{"x": x, "y": x} for x in [0, 0.5, 0.5, 1]]}, -32602),
        ("layer.filter_preview", {"name": "Ink", "scope": "selection", "effect": "gaussian_blur",
                                  "radius": 4, "hue": 30}, -32602),
    ]
    with patch("artlab.protocol.transport.validate_params", side_effect=lambda method, params: params):
        for method, params, code in retired:
            try:
                client.call(method, params)
            except RpcError as exc:
                assert exc.code == code, (method, exc.as_dict())
            else:
                raise AssertionError(f"Krita unexpectedly accepted {method} {params}")
    output=root/'build/tests'/('selection-'+k.instance)
    output.mkdir(parents=True)
    call('doc_create',width=160,height=96)
    assert not call('selection_info')['active']
    assert call('selection_rectangle',x=0,y=0,width=160,height=96)['active']
    assert call('selection_rectangle',**rect)['bounds']==rect
    ping = call("ping")
    pin = dict(expected_run_id=ping["run_id"], expected_document_generation=ping["document_generation"])
    original = call("doc_info")
    # Compare the entire settled document. The v7 writer can still be
    # committing the preceding valid selection while stale requests fail.
    deadline = time.monotonic() + 5
    while original["history"].get("pending_frames") or original["history"].get("pending_bytes"):
        assert time.monotonic() < deadline, original["history"]
        time.sleep(.02)
        settled = call("doc_info")
        assert original | {"history": settled["history"]} == settled
        assert original["history"]["queued_step"] == settled["history"]["queued_step"]
        original = settled
    wrong = dict(name=original["layers"][0]["name"], expected_layer_uuid="{12345678-abcd-abcd-abcd-123456789abc}")
    for method, extra in (("selection.clear", dict(expected_document_generation=ping["document_generation"]+1)),
                          ("layer.create", dict(name="Stale", expected_document_generation=0)),
                          ("layer.update", wrong | dict(visible=False)), ("selection.alpha", wrong)):
        try:
            client.call(method, pin | extra)
        except RpcError as error:
            assert error.code == -32004, error.as_dict()
        else:
            raise AssertionError(f"Unexpected stale target accepted for {method}")
    current = call("doc_info")
    assert current == original, {key: (v, current.get(key)) for key, v in original.items() if v != current.get(key)}
    assert call("selection_info")["bounds"] == rect
    for bad in [dict(x=-1),dict(y=96),dict(width=2147483647),dict(height=0)]:
        try:call('selection_rectangle',**(rect|bad))
        except RuntimeError as e:
            assert '32602' in str(e),e
        else:raise AssertionError(bad)
        assert call('selection_info')['bounds']==rect
    call('set_brush',preset_name='b) Basic-5 Size',size=12)
    def line(y):
        call('stroke',color='#112233',points=[dict(x=8,y=y),dict(x=153,y=y)],dispatch_mode='engine_stroke')
        call('observe_canvas')
        return Image.open(io.BytesIO(k.images[0])).convert('RGB')
    call('record_start', output_dir=str(output/'recording'), substrokes=False)
    initial=line(36)
    call('record_stop')
    frames=list(RecordingBundle(output/'recording').projections())
    assert len(frames)>1 and frames[-1][2].convert('RGB').tobytes()==initial.tobytes()
    white=(255,255,255)
    assert initial.getpixel((65,36))==(17,34,51)
    assert all(initial.getpixel((x,y))==white for x in range(160) for y in range(96)
               if not(37<=x<99 and 21<=y<57))
    assert not call('selection_clear')['active']
    assert call('undo')['undone']==1
    assert call('selection_info')['bounds']==rect
    assert call('redo')['redone']==1
    assert not call('selection_info')['active']
    assert line(80).getpixel((24,80))==(17,34,51)
    path=output/'selection.kra'
    call('selection_rectangle',**rect)
    call('doc_save',path=str(path))
    call('doc_close',force=False)
    call('doc_open',path=str(path))
    state=call('selection_info')
    print('Reopened',path,state)
    assert state['active'] and state['bounds']==rect
    call('set_brush',preset_name='b) Basic-5 Size',size=12)
    after=line(49)
    assert after.getpixel((36,49))==after.getpixel((99,49))==white
    assert after.getpixel((37,49))==after.getpixel((98,49))==(17,34,51)
    call('doc_close',force=True)
    call('doc_create',mode='true_pixel',grid_width=8,grid_height=8,pixel_scale=4)
    try:call('selection_rectangle',x=1,y=1,width=3,height=3)
    except RuntimeError as e:assert '32003' in str(e)
    else:raise AssertionError('accepted in pixel mode')
print('Passed native selection, recording and paint checks',exe)
