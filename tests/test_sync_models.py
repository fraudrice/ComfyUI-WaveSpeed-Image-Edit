"""Offline checks for the scheduled WaveSpeed catalog refresh."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools import sync_models


def editor(mid="studio/edit", *, masked=False):
    properties = {
        "image": {"type": "string"},
        "prompt": {"type": "string"},
        "output_format": {"type": "string", "enum": ["png", "svg"]},
        "enable_safety_checker": {"type": "boolean", "default": True},
        "hf_api_token": {"type": "string"},
    }
    if masked:
        properties["mask_url"] = {"type": "string"}
    run = {
        "type": "model_run",
        "method": "POST",
        "api_path": f"/api/v3/{mid}",
        "request_schema": {"properties": properties, "required": ["image"], "x-order-properties": ["prompt"]},
    }
    return {"model_id": mid, "type": "image-to-image", "api_schema": {"api_schemas": [run]}}


class SyncTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "models.json"
        self.masked = editor("studio/mask", masked=True)
        self.model = editor()

    def sync(self, *models):
        output = io.StringIO()
        with redirect_stdout(output):
            sync_models.update({"code": 200, "data": list(models)}, self.path)
        return output.getvalue()

    def test_only_editors_and_supported_options_are_kept(self):
        self.sync(self.masked, self.model, {"type": "text-to-video", "model_id": "studio/movie"})
        models = json.loads(self.path.read_text())
        self.assertEqual(list(models), ["studio/edit", "studio/mask"])
        fields = models["studio/edit"]
        self.assertEqual(list(fields), ["prompt", "image", "output_format", "enable_safety_checker"])
        self.assertTrue(fields["image"]["required"])
        self.assertEqual(fields["output_format"]["enum"], ["png"])
        self.assertTrue(fields["enable_safety_checker"]["default"])

    def test_idempotent_refresh_and_widget_order_change(self):
        self.sync(self.model, self.masked)
        original = self.path.read_bytes()
        self.assertIn("up to date", self.sync(self.masked, self.model))
        self.assertEqual(self.path.read_bytes(), original)
        self.model["api_schema"]["api_schemas"][0]["request_schema"]["x-order-properties"] = ["image"]
        output = self.sync(self.model, self.masked, editor("studio/new"))
        self.assertIn("Changed (1) `studio/edit`", output)
        self.assertIn("Added (1) `studio/new`", output)
        self.assertEqual(next(iter(json.loads(self.path.read_text())["studio/edit"])), "image")

    def test_rejected_updates_preserve_the_previous_snapshot(self):
        self.sync(self.model, self.masked)
        original = self.path.read_bytes()
        bad_path = editor()
        bad_path["api_schema"]["api_schemas"][0]["api_path"] = "/api/v3/other"
        required_token = editor()
        required_token["api_schema"]["api_schemas"][0]["request_schema"]["required"].append("hf_api_token")
        for cases in [
            (),
            (self.model,),
            (self.masked,),
            (self.model, self.model, self.masked),
            (editor("studio/../other"), self.masked),
            (bad_path, self.masked),
            (required_token, self.masked),
        ]:
            with self.assertRaises(ValueError):
                self.sync(*cases)
            self.assertEqual(self.path.read_bytes(), original)

    def test_small_removals_are_reported(self):
        editors = [editor(f"studio/edit-{i}") for i in range(9)]
        self.sync(self.masked, *editors)
        self.assertIn("Removed (1) `studio/edit-8`", self.sync(self.masked, *editors[:-1]))
        self.assertNotIn("studio/edit-8", json.loads(self.path.read_text()))

    def test_version_advances_once_per_catalog_change(self):
        project = self.path.with_name("pyproject.toml")
        project.write_text('[project]\nversion = "1.2.9"\n')
        body = {"code": 200, "data": [self.model, self.masked]}
        with redirect_stdout(io.StringIO()):
            sync_models.update(body, self.path, project)
            sync_models.update(body, self.path, project)
        self.assertEqual(project.read_text(), '[project]\nversion = "1.2.10"\n')
        original = self.path.read_bytes()
        project.write_text('[project]\nversion = "unknown"\n')
        body["data"].append(editor("studio/new"))
        with self.assertRaises(ValueError), redirect_stdout(io.StringIO()):
            sync_models.update(body, self.path, project)
        self.assertEqual(self.path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
