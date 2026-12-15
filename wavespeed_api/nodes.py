"""Two stable ComfyUI V3 nodes. Only model-specific controls live inside the dropdown."""

from __future__ import annotations

import asyncio

import aiohttp
import torch
from comfy_api.latest import io

from . import catalog, client, config, imaging

TIPS = {
    "prompt": "Describe the change. The source is image 1, followed by references in socket order.",
    "negative_prompt": "Describe what to avoid.",
    "strength": "Lower values preserve more of the source image.",
    "aspect_ratio": "Leave on model default to let the model choose the output shape.",
    "num_images": "Number of results requested. More images may cost more.",
    "max_images": "Maximum results for a sequence. Match the number requested in the prompt.",
    "model": "Krea Berry prioritizes quality. Jam prioritizes speed and ignores negative prompts.",
    "edit_precision": "High precision follows the source dimensions and targets local changes.",
    "distance": "0 = close-up, 1 = medium, 2 = wide.",
    "loras": "One public LoRA path or URL per line, optionally followed by a space and a scale from 0 to 4.",
    "structured_prompt": "Optional structured prompt in JSON.",
    "structured_instruction": "Advanced JSON instructions in place of the prompt.",
    "lora_weights": "Public Hugging Face path to the LoRA weights.",
    "background": "A transparent background uses a PNG output. The mask output contains transparency.",
}


def model_inputs(editor: catalog.Editor) -> list:
    inputs = []
    if editor.max_references:
        names = [f"reference_{i}" for i in range(1, editor.max_references + 1)]
        inputs.append(
            io.Autogrow.Input(
                "references",
                template=io.Autogrow.TemplateNames(io.Image.Input("image"), names=names, min=0),
                tooltip=f"Optional additional images. Up to {editor.max_references} after the source, counting batches.",
            )
        )
    if "markup_image" in editor.fields:
        inputs.append(io.Image.Input("markup_image", optional=True, tooltip="Transparent RGBA annotation overlay."))
    for name, field in editor.fields.items():
        if name in catalog.MEDIA or name in ("seed", "bounding_boxes"):
            continue
        key = "variant" if name == "model" else name
        tip = TIPS.get(name)
        kind = field["type"]
        default = field.get("default")
        if "enum" in field:
            options = field["enum"]
            if default is None:
                if not field.get("required"):
                    options = [catalog.AUTO, *options]
                default = options[0]
            inputs.append(io.Combo.Input(key, options=options, default=default, tooltip=tip))
        elif name == "size":
            defaults = (default or "0*0").split("*")
            tip = f"Set both dimensions to 0 for model sizing, or both to {field['minimum']}–{field['maximum']} pixels."
            for axis, value in zip(("width", "height"), defaults):
                inputs.append(io.Int.Input(axis, default=int(value), min=0, max=field["maximum"], step=8, tooltip=tip))
        elif kind == "boolean":
            inputs.append(io.Boolean.Input(key, default=default if default is not None else False, tooltip=tip))
        elif kind in ("integer", "number"):
            widget = io.Int.Input if kind == "integer" else io.Float.Input
            lo, hi = field.get("minimum", 0), field.get("maximum", 2**31 - 1)
            inputs.append(
                widget(
                    key,
                    default=lo if default is None else default,
                    min=lo,
                    max=hi,
                    step=1 if kind == "integer" else 0.01,
                    tooltip=tip,
                )
            )
        elif kind == "string" or name == "loras":
            inputs.append(
                io.String.Input(
                    key,
                    default=default or "",
                    multiline=name != "lora_weights",
                    advanced=name.startswith("structured_"),
                    tooltip=tip,
                )
            )
        else:
            raise ValueError(f"Unhandled WaveSpeed field {editor.id}/{name} ({kind}).")
    return inputs


def _schema(masked: bool) -> io.Schema:
    options = [io.DynamicCombo.Option(mid, model_inputs(editor)) for mid, editor in catalog.editors(masked).items()]
    inputs = [io.Image.Input("image", tooltip="Source image to edit. Additional batch items count as references.")]
    if masked:
        inputs.append(
            io.Mask.Input(
                "mask", tooltip="White (1) selects what to edit. Resized to the source and thresholded at 0.5."
            )
        )
    inputs.extend(
        [
            io.DynamicCombo.Input("model", options=options, tooltip="Bundled WaveSpeed image editing endpoints."),
            io.Int.Input(
                "seed",
                default=0,
                min=0,
                max=2**31 - 1,
                control_after_generate=True,
                tooltip="Change or randomize to make a new paid request. Sent to WaveSpeed only if this editor accepts seed.",
            ),
            io.String.Input(
                "extra_json",
                default="",
                multiline=True,
                advanced=True,
                tooltip='Optional model parameters as a JSON object, e.g. {"quality":"high"}. Overrides widgets. No media or keys.',
            ),
            io.Int.Input(
                "timeout",
                default=900,
                min=30,
                max=7200,
                advanced=True,
                tooltip="Seconds to wait for the submitted edit.",
            ),
        ]
    )
    return io.Schema(
        node_id="WaveSpeedMaskedEdit" if masked else "WaveSpeedEditImage",
        display_name="WaveSpeed Masked Edit" if masked else "WaveSpeed Edit Image",
        category="WaveSpeed Image Edit",
        description=(
            "Inpaint or erase the selected area." if masked else "Edit an image or combine it with references."
        )
        + " Sends inputs to WaveSpeed AI and uses your API credits.",
        inputs=inputs,
        outputs=[
            io.Image.Output(display_name="images"),
            io.String.Output(display_name="urls", tooltip="Original result URLs, one per line."),
            io.Mask.Output(display_name="transparency", tooltip="1 where the output is transparent, 0 where opaque."),
        ],
        hidden=[io.Hidden.unique_id],
    )


async def _execute(masked, image, mask, model, seed, extra_json, timeout, hidden):
    mid = model.get("model") if isinstance(model, dict) else None
    editor = catalog.editors(masked).get(mid)
    if editor is None:
        raise ValueError(f"Unknown WaveSpeed model for this node: {mid!r}. Select a model from the dropdown.")

    key = config.api_key()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120, sock_connect=20)) as session:
        api = client.Client(session, key, hidden.unique_id if hidden else None)

        async def upload(tensor):
            api.progress("uploading image")
            return await api.upload(await asyncio.to_thread(imaging.png, tensor))

        payload = await editor.build(model, image, mask, seed, extra_json, upload)
        urls = await api.run(mid, payload, timeout)
        images, masks = [], []
        size = None
        for index, url in enumerate(urls, start=1):
            api.progress(f"downloading {index}/{len(urls)}")
            rgb, alpha = await asyncio.to_thread(imaging.decode, await api.download(url), size)
            size = (rgb.shape[1], rgb.shape[0])
            images.append(rgb)
            masks.append(alpha)
    if len(images) == 1:
        return io.NodeOutput(images[0].unsqueeze(0), urls[0], masks[0].unsqueeze(0))
    return io.NodeOutput(torch.stack(images), "\n".join(urls), torch.stack(masks))


class WaveSpeedEditImage(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(masked=False)

    @classmethod
    async def execute(cls, image, model, seed=0, extra_json="", timeout=900) -> io.NodeOutput:
        return await _execute(False, image, None, model, seed, extra_json, timeout, cls.hidden)


class WaveSpeedMaskedEdit(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(masked=True)

    @classmethod
    async def execute(cls, image, mask, model, seed=0, extra_json="", timeout=900) -> io.NodeOutput:
        return await _execute(True, image, mask, model, seed, extra_json, timeout, cls.hidden)
