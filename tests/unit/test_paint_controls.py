"""Preflight boundaries for mask painting, dynamic proofs, warps and history forks."""
from base64 import b64encode
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from artlab.painting.proof import compare_proofs
from artlab.painting.review import review
from artlab.protocol.messages import ProtocolError
from artlab.protocol.validation import validate_params
from artlab.recording.branches import history_branch

ID = "{12345678-1234-1234-1234-1234567890ab}"
POINTS = [dict(x=1, y=1), dict(x=20, y=10)]
AREA = dict(x=0, y=0, width=24, height=12)


class PaintControls(unittest.TestCase):
    def test_mask_payload_is_action_specific(self):
        common = dict(name="Ink", mask_uuid=ID)
        pen = common | dict(action="paint", size=12, points=POINTS, value=0)
        for args in (pen, pen | dict(value=255), common | dict(action="observe", crop_rect=AREA)):
            validate_params("layer.mask", args)
        for edit in (dict(value=256), dict(value=-1), dict(points=[]), dict(action="observe"),
                     dict(action="remove"), dict(crop_rect=AREA)):
            with self.assertRaises(ValueError):
                validate_params("layer.mask", pen | edit)

    def test_warp_cannot_fall_back_to_an_affine_edit(self):
        first = dict(scope="layer", name="Ink", new_name="Trial", group_name="Options",
                     pushes=[dict(x=40, y=5, radius=20, dx=2, dy=3)])
        validate_params("layer.transform", first)
        for edit in (dict(dx=2), dict(scope="selection"), dict(group_name="Trial"),
                     dict(source_uuid=ID), dict(previous_uuid=ID), dict(pushes=[])):
            with self.assertRaises(ValueError):
                validate_params("layer.transform", first | edit)

    def test_dynamics_preserve_legacy_dispatch(self):
        stroke = dict(points=POINTS)
        self.assertEqual(validate_params("input.stroke", stroke)["dispatch_mode"], "gui_tablet")
        dynamic = stroke | dict(dynamics=dict(size=[0, 1], speed=[1, .2]))
        self.assertEqual(validate_params("input.stroke", dynamic)["dispatch_mode"], "engine_stroke")
        for edit in (dict(dispatch_mode="gui_tablet"), dict(points=[POINTS[0]]), dict(dynamics={}),
                     dict(dynamics={"flow": [0]}), dict(dynamics={"speed": [0, 1]})):
            with self.assertRaises(ValueError):
                validate_params("input.stroke", dynamic | edit)

    def test_multi_proof_validates_all_and_rejects_drift(self):
        live = Mock()
        args = dict(target_layer="Ink", points=POINTS, crop_rect=AREA)
        with self.assertRaises(ValueError):
            compare_proofs(live, args | dict(variants=[dict(dynamics={})]))
        live.execute.assert_not_called()
        buf = BytesIO()
        Image.new("RGBA", (24, 12)).save(buf, "PNG")
        base = dict(target_uuid=ID, canvas_width=100, canvas_height=100, source_sha256="initial",
                    document_generation=1, frame_revision=2, area=AREA, base64=b64encode(buf.getvalue()))
        for change in (dict(source_sha256="new"), dict(frame_revision=3), dict(target_uuid="other")):
            live.execute.side_effect = [base, base | change]
            with self.assertRaises(ProtocolError):
                compare_proofs(live, args | dict(variants=[dict(size=24)]))

    def test_layer_review_rejects_incompatible_sources_before_read(self):
        reference = Mock()
        options = dict(reference_path="unused", layer_views=[dict(layers=["a"])])
        for invalid in (dict(current_path="other"), dict(panels=["current"]*6), dict(summary_only=True)):
            with self.assertRaises(ValueError):
                review(None, reference, options | invalid)
        reference.read.assert_not_called()

    def test_branch_failure_leaves_no_destination(self):
        with TemporaryDirectory() as folder, patch("artlab.recording.branches._instance") as instance:
            root = Path(folder)
            source = root / "work.artlab"
            source.write_bytes(b"source")
            with self.assertRaisesRegex(ValueError, "new branch directory"):
                history_branch(source, 0, root)
            with patch("artlab.recording.branches._directory", side_effect=ValueError("No committed step")):
                with self.assertRaisesRegex(ValueError, "committed"):
                    history_branch(source, 99, root / "trial")
            instance.assert_not_called()
            self.assertFalse((root / "trial").exists())
            self.assertEqual(source.read_bytes(), b"source")
