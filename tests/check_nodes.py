"""Run with ComfyUI's Python: python tests/check_nodes.py /path/to/ComfyUI. No API calls."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import aiohttp
import torch

PACK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(sys.argv.pop(1)).resolve()) if len(sys.argv) > 1 else str(Path.cwd()))
spec = importlib.util.spec_from_file_location("ws_pack", PACK / "__init__.py")
pack = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = pack
spec.loader.exec_module(pack)

from comfy_api.latest import _io
from ws_pack.wavespeed_api import catalog, client, config, imaging, nodes

IMAGE = torch.zeros((1, 8, 12, 3))
MASK = torch.tensor([[[1.0, 0.0]]])
PROMPT = "Change the cup to blue."
NANO = "google/nano-banana-pro/edit"
FLUX = "wavespeed-ai/flux-fill-dev"
IDEOGRAM = "ideogram-ai/ideogram-v4.5/edit"


async def upload(image):
    return "https://example.org/image.png"


class NodeTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_models_through_comfy(self):
        extension = await pack.comfy_entrypoint()
        classes = await extension.get_node_list()
        self.assertEqual(classes, [nodes.WaveSpeedEditImage, nodes.WaveSpeedMaskedEdit])
        schemas = json.loads(catalog.MODELS.read_text())
        for masked, cls in enumerate(classes):
            cls.GET_SCHEMA()
            inputs = cls.INPUT_TYPES()
            self.assertTrue(inputs["required"]["seed"][1]["control_after_generate"])
            self.assertEqual("mask" in inputs["required"], bool(masked))
            options = inputs["required"]["model"][1]["options"]
            self.assertEqual({o["key"] for o in options}, catalog.editors(bool(masked)).keys())
            for option in options:
                mid = option["key"]
                with self.subTest(model=mid, masked=masked):
                    fields = schemas[mid]
                    flat = {"model": mid, "seed": 12345, "image": IMAGE, "timeout": 900, "extra_json": ""}
                    if masked:
                        flat["mask"] = MASK
                    for name, (kind, attrs) in option["inputs"]["required"].items():
                        if kind != "COMFY_AUTOGROW_V3":
                            flat["model." + name] = PROMPT if name == "prompt" else attrs["default"]
                    # Exercise the same flattening and nesting used when a live graph executes.
                    expanded, _, paths = _io.get_finalized_class_inputs(inputs, flat)
                    self.assertFalse(expanded["required"].keys() - flat.keys())
                    values = _io.build_nested_inputs(flat, paths)["model"]
                    editor = catalog.editors(bool(masked))[values["model"]]
                    payload = await editor.build(values, IMAGE, MASK if masked else None, 12345, "", upload)
                    self.assertFalse(payload.keys() - fields.keys())
                    self.assertTrue(all(name in payload for name, f in fields.items() if f.get("required")))
                    self.assertEqual(bool({"mask_url", "mask_image"} & payload.keys()), bool(masked))
                    self.assertEqual(payload.get("seed"), 12345 if "seed" in fields else None)
                    self.assertTrue(("image" in payload) ^ ("images" in payload))
                    json.dumps(payload, allow_nan=False)
            print(f"{cls.__name__}: {len(options)} model payloads checked")

    async def test_model_dependent_seed_and_safety(self):
        # Exercise optional schema fields even when the live catalog has no safety control.
        editor = catalog.Editor(
            "test/editor",
            {
                "image": {"type": "string"},
                "seed": {"type": "integer"},
                "enable_safety_checker": {"type": "boolean", "default": True},
                "safety_tolerance": {"type": "string", "enum": ["1", "2"], "default": "2"},
                "safety_level": {"type": "integer", "minimum": 0, "maximum": 5, "default": 3},
            },
        )
        controls = {inp.id: inp for inp in nodes.model_inputs(editor)}
        self.assertIsInstance(controls["enable_safety_checker"], _io.Boolean.Input)
        self.assertIsInstance(controls["safety_tolerance"], _io.Combo.Input)
        self.assertIsInstance(controls["safety_level"], _io.Int.Input)
        self.assertTrue(editor.parameters({}, 0, "")["enable_safety_checker"])
        values = {"enable_safety_checker": False, "safety_tolerance": "1", "safety_level": 4}
        self.assertEqual(editor.parameters(values, 41, ""), {**values, "seed": 41})
        self.assertEqual(editor.parameters(values, 42, ""), {**values, "seed": 42})
        self.assertNotIn("seed", catalog.editors(False)[NANO].parameters({"prompt": PROMPT}, 123, ""))

    async def test_reference_order_and_limit(self):
        async def identify(img):
            return int(img[0, 0, 0])

        refs = {"reference_10": IMAGE + 10, "reference_2": IMAGE + 2}
        values = {"prompt": PROMPT, "references": refs}
        payload = await catalog.editors(False)[NANO].build(values, torch.cat([IMAGE, IMAGE + 1]), None, 0, "", identify)
        self.assertEqual(payload["images"], [0, 1, 2, 10])
        self.assertNotIn("aspect_ratio", payload)
        payload = await catalog.editors(True)[IDEOGRAM].build(values, IMAGE, MASK, 0, "", upload)
        self.assertEqual(len(payload["reference_images"]), 2)
        self.assertNotIn("aspect_ratio", payload)
        self.assertIn("mask_url", payload)
        self.assertEqual(catalog.editors(True)["google/nano-banana-3/edit"].max_references, 12)
        self.assertEqual(catalog.editors(True)["bria/fibo-2.0/edit"].max_references, 0)
        self.assertNotIn(FLUX, catalog.editors(False))
        self.assertNotIn(NANO, catalog.editors(True))

    async def test_mask_size_and_polarity(self):
        for mid in [FLUX, IDEOGRAM]:
            uploaded = []

            async def capture(image, uploaded=uploaded):
                uploaded.append(image)
                return await upload(image)

            await catalog.editors(True)[mid].build({"prompt": PROMPT}, IMAGE, MASK, 7, "", capture)
            result, _ = imaging.decode(imaging.png(uploaded[-1]))
            self.assertEqual(result.shape, IMAGE.shape[1:])
            self.assertEqual(result[0, 0, 0], int(mid != IDEOGRAM))
            self.assertEqual(result[-1, -1, 0], int(mid == IDEOGRAM))

    async def test_validation_precedes_any_upload(self):
        sender = AsyncMock()
        for image, mask, prompt, extra in [
            (IMAGE, None, PROMPT, ""),
            (IMAGE, MASK * 0, PROMPT, ""),
            (IMAGE, MASK * 0 + 1, PROMPT, ""),
            (IMAGE.repeat(2, 1, 1, 1), MASK, PROMPT, ""),
            (IMAGE, MASK, " ", ""),
            (IMAGE, MASK, PROMPT, "{"),
            (IMAGE, MASK, PROMPT, '{"mask_image":"override"}'),
            (IMAGE, MASK, PROMPT, '{"num_images":999}'),
        ]:
            with self.assertRaises(ValueError):
                await catalog.editors(True)[FLUX].build({"prompt": prompt}, image, mask, 0, extra, sender)
        sender.assert_not_awaited()

    def test_sizes_variants_and_loras(self):
        values = {"prompt": PROMPT, "width": 1024, "height": 768, "variant": "jam", "negative_prompt": "green"}
        params = catalog.editors(False)["krea/v3/edit"].parameters(values, 1, "")
        self.assertEqual(params["model"], "jam")
        self.assertNotIn("negative_prompt", params)
        self.assertEqual(params["size"], "1024*768")
        values["loras"] = "https://example.org/weights.safetensors 0.75"
        params = catalog.editors(True)[FLUX].parameters(values, 1, '{"num_images":2}')
        self.assertEqual(params["loras"][0]["scale"], 0.75)
        self.assertEqual(params["num_images"], 2)
        with self.assertRaises(ValueError):
            catalog.editors(True)[FLUX].parameters({**values, "height": 0}, 1, "")


class ConfigTests(unittest.TestCase):
    def test_official_pack_key_lookup(self):
        predictor = type("Predictor", (), {"__module__": "vendor.wavespeed_predictor"})
        registry = SimpleNamespace(NODE_CLASS_MAPPINGS={"WaveSpeedAIPredictor": predictor})
        module = SimpleNamespace(get_api_key_from_config=lambda: "from-official")
        with patch.dict(sys.modules, {"nodes": registry, predictor.__module__: module}):
            self.assertEqual(config._official_key(), "from-official")

    def test_settings_file_and_precedence(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(config, "CONFIG", Path(tmp) / "config.json"),
            patch.dict(os.environ, WAVESPEED_API_KEY=""),
            patch.object(config, "_official_key", return_value=None) as official,
        ):
            with self.assertRaisesRegex(ValueError, "WAVESPEED_API_KEY"):
                config.api_key()
            config.CONFIG.write_text('{"keep":true}')
            config._save("local")
            self.assertEqual(config.api_key(), "local")
            if os.name == "posix":
                self.assertEqual(config.CONFIG.stat().st_mode & 0o777, 0o600)
            official.return_value = "official"
            self.assertEqual(config.api_key(), "official")
            os.environ["WAVESPEED_API_KEY"] = "env"
            self.assertEqual(config.api_key(), "env")
            config._save("")
            self.assertEqual(json.loads(config.CONFIG.read_text()), {"keep": True})


def response(data=None, *, status=200, headers=None, content=b""):
    reply = SimpleNamespace(
        status=status,
        headers=headers or {},
        read=AsyncMock(return_value=content),
        json=AsyncMock(return_value={"code": status, "data": data}),
    )
    return AsyncMock(__aenter__=AsyncMock(return_value=reply))


class ClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = Mock()
        self.api = client.Client(self.session, "test-key")
        self._start_patch(patch.object(client, "check_interrupt"))
        self.wait = self._start_patch(patch.object(client, "wait", new_callable=AsyncMock))

    def _start_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    async def test_node_upload_poll_retry_and_download(self):
        signed = "https://storage.example.org/input?token=a%2Fb%3D"
        source = "https://storage.example.org/source.png"
        output = "https://storage.example.org/result.png"
        headers = {"Content-Type": "image/png", "If-None-Match": "*"}
        ticket = {"download_url": source, "upload": {"method": "PUT", "url": signed, "headers": headers}}
        self.session.request.side_effect = [
            response(ticket),
            response(status=204),
            response({"id": "abc", "status": "created"}),
            response(status=429, headers={"Retry-After": "7"}),
            response({"status": "processing"}),
            response({"status": "completed", "outputs": [output, {"url": output}]}),
            response(content=imaging.png(IMAGE[0])),
            response(content=imaging.png(torch.zeros((4, 4, 4)))),
        ]
        session = AsyncMock(__aenter__=AsyncMock(return_value=self.session))
        with (
            patch.object(config, "api_key", return_value="test-key"),
            patch.object(aiohttp, "ClientSession", return_value=session),
        ):
            result = await nodes.WaveSpeedEditImage.execute(IMAGE, {"model": NANO, "prompt": PROMPT}, seed=99)
        images, urls, masks = result.result
        self.assertEqual(images.shape, (2, 8, 12, 3))
        self.assertEqual(urls.splitlines(), [output, output])
        self.assertTrue((masks[0] == 0).all() and (masks[1] == 1).all())
        calls = self.session.request.call_args_list
        self.assertEqual([c.args[0] for c in calls], ["POST", "PUT", "POST", "GET", "GET", "GET", "GET", "GET"])
        self.assertEqual(str(calls[1].args[1]), signed)
        self.assertEqual(calls[1].kwargs["headers"], headers)
        self.assertEqual(calls[0].kwargs["json"]["size"], len(calls[1].kwargs["data"]))
        self.assertEqual(calls[2].kwargs["json"]["images"], [source])
        self.assertEqual(str(calls[2].args[1]), f"{client.API}/{NANO}")
        self.assertEqual(str(calls[3].args[1]), f"{client.API}/predictions/abc/result")
        for call in calls:
            self.assertEqual("Authorization" in call.kwargs.get("headers", {}), call.args[1].host == "api.wavespeed.ai")
        self.wait.assert_any_await(7)

    async def test_invalid_ticket_never_uploads(self):
        ticket = {
            "download_url": "https://cdn.example.org/image.png",
            "upload": {"method": "PUT", "url": "http://example.org/unsafe"},
        }
        self.session.request.return_value = response(ticket)
        with self.assertRaisesRegex(client.WaveSpeedError, "invalid media URL"):
            await self.api.upload(b"png")
        self.session.request.assert_called_once()

    async def test_submit_never_repeats(self):
        for failure in (response(status=503), aiohttp.ClientConnectionError(), asyncio.TimeoutError()):
            self.session.request.reset_mock()
            self.session.request.side_effect = [failure]
            with self.assertRaisesRegex(client.WaveSpeedError, "History"):
                await self.api.run(NANO, {}, 5)
            self.session.request.assert_called_once()

    async def test_terminal_states_and_timeout(self):
        for state in (*client.TERMINAL, "completed"):
            self.session.request.return_value = response({"id": "abc", "status": state, "outputs": []})
            with self.assertRaisesRegex(client.WaveSpeedError, "abc"):
                await self.api.run(NANO, {}, 5)
        self.session.request.return_value = response({"id": "abc", "status": "created"})
        with self.assertRaisesRegex(client.WaveSpeedError, "may still finish"):
            await self.api.run(NANO, {}, 0)


if __name__ == "__main__":
    unittest.main()
