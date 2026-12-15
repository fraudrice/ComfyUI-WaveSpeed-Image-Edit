"""Local, reviewed model schemas shared by ComfyUI widgets and request construction."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from . import imaging

MODELS = Path(__file__).with_name("models.json")
MASK_FIELDS = ("mask_image", "mask_url")
REFERENCE_FIELDS = ("images", "reference_images", "reference")
MEDIA = {"image", "markup_image", *MASK_FIELDS, *REFERENCE_FIELDS}
AUTO = "(model default)"


@dataclass(frozen=True)
class Editor:
    id: str
    fields: dict

    @property
    def mask_key(self) -> str | None:
        return next((key for key in MASK_FIELDS if key in self.fields), None)

    @property
    def reference_key(self) -> str | None:
        return next((key for key in REFERENCE_FIELDS if key in self.fields), None)

    @property
    def max_references(self) -> int:
        key = self.reference_key
        if not key:
            return 0
        # When the endpoint uses "images", its first item is the mandatory source.
        return self.fields[key]["maxItems"] - (key == "images")

    def parameters(self, values: dict, seed: int, extra_json: str) -> dict:
        """Build and validate all non-media fields before any upload."""
        try:
            extra = json.loads(extra_json) if extra_json.strip() else {}
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid extra_json at line {exc.lineno}, column {exc.colno}: {exc.msg}") from None
        if not isinstance(extra, dict):
            raise TypeError("extra_json must be a JSON object.")
        unsupported = extra.keys() - (self.fields.keys() - MEDIA - {"seed"})
        if unsupported:
            raise ValueError(f"Unsupported extra_json fields for {self.id}: {', '.join(sorted(unsupported))}")

        payload = {}
        if "seed" in self.fields:
            payload["seed"] = seed
        for key, field in self.fields.items():
            if key in MEDIA or key == "seed":
                continue
            if key in extra:
                value = extra[key]
            elif key == "size" and "enum" not in field:
                w, h = values.get("width", 0), values.get("height", 0)
                value = f"{w}*{h}" if w or h else field.get("default")
            elif key == "loras":
                value = _loras(values.get("loras", ""))
            else:
                widget = "variant" if key == "model" else key
                value = values.get(widget, field.get("default"))
            if isinstance(value, str):
                value = value.strip()
            if value is None or value == "" or ("enum" in field and value == AUTO):
                if field.get("required"):
                    raise ValueError(f"Enter a value for {key} on {self.id}.")
                continue
            _validate(key, value, field)
            payload[key] = value

        structured = payload.get("structured_instruction") or payload.get("structured_prompt")
        if self.id == "bria/fibo-2.0/edit" and bool(payload.get("prompt")) == bool(structured):
            raise ValueError("Supply either a prompt or a structured instruction.")
        if structured:
            try:
                json.loads(structured)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid structured prompt JSON: {exc.msg}") from None
        if self.id == "wavespeed-ai/image-eraser" and not self.mask_key and not payload.get("prompt"):
            raise ValueError("Describe the object to erase, or use WaveSpeed Masked Edit.")
        if (
            self.id == "ideogram-ai/ideogram-v4.6/edit"
            and payload.get("quality") == "very_low"
            and payload.get("resolution") == "4k"
        ):
            raise ValueError("Ideogram 4.6 very_low quality supports at most 2k.")
        if payload.get("background") == "transparent" and payload.get("output_format") == "jpeg":
            payload["output_format"] = "png"
        if self.id == "krea/v3/edit" and payload.get("model") == "jam":
            payload.pop("negative_prompt", None)
        return payload

    async def build(self, values: dict, image, mask, seed: int, extra_json: str, upload) -> dict:
        payload = self.parameters(values, seed, extra_json)
        sources = imaging.split_batch(image)
        if not sources:
            raise ValueError("Connect a source image.")
        source, *refs = sources
        refs.extend(imaging.references(values.get("references")))
        if len(refs) > self.max_references:
            raise ValueError(
                f"{self.id} accepts at most {self.max_references + 1} input image(s) including the source. "
                f"Received {len(refs) + 1}, counting all batch items."
            )
        if self.mask_key:
            mask = imaging.edit_mask(mask, source, invert=self.id.startswith("ideogram-ai/"))
        markup = imaging.split_batch(values.get("markup_image"))
        if markup and ("markup_image" not in self.fields or len(markup) != 1 or markup[0].shape[-1] != 4):
            raise ValueError("Markup requires one RGBA annotation image on an editor that supports it.")

        if self.reference_key == "images":
            payload["images"] = [await upload(img) for img in [source, *refs]]
        else:
            payload["image"] = await upload(source)
            if refs:
                payload[self.reference_key] = [await upload(img) for img in refs]
        if self.mask_key:
            payload[self.mask_key] = await upload(mask)
        if markup:
            payload["markup_image"] = await upload(markup[0])
        return payload


def _loras(text: str) -> list[dict] | None:
    result = []
    for line in text.splitlines():
        if not line.strip():
            continue
        path, *weight = line.split()
        if len(weight) > 1:
            raise ValueError("Enter one LoRA path per line, optionally followed by its scale.")
        result.append({"path": path, "scale": float(weight[0]) if weight else 1.0})
    return result or None


def _validate(key: str, value, field: dict):
    if "enum" in field and value not in field["enum"]:
        raise ValueError(f"Invalid {key}. Choose one of {field['enum']}.")
    kind = field["type"]
    if kind == "string":
        if not isinstance(value, str) or ("maxLength" in field and len(value) > field["maxLength"]):
            raise ValueError(f"Invalid text or length for {key}.")
        if key == "size" and "enum" not in field:
            lo, hi = field["minimum"], field["maximum"]
            sides = value.split("*")
            if len(sides) != 2 or not all(s.isdigit() and lo <= int(s) <= hi for s in sides):
                raise ValueError(f"Set both width and height to {lo}–{hi} pixels, or both to 0 for automatic sizing.")
    elif kind == "boolean":
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be a boolean.")
    elif kind in ("integer", "number"):
        types = (int,) if kind == "integer" else (int, float)
        if type(value) not in types or not math.isfinite(value):
            raise ValueError(f"{key} must be a finite {kind}.")
        if not field.get("minimum", -math.inf) <= value <= field.get("maximum", math.inf):
            raise ValueError(f"{key} is outside the model's allowed range.")
    elif kind == "array":
        if not isinstance(value, list) or len(value) > field["maxItems"]:
            raise ValueError(f"{key} must be an array of at most {field['maxItems']} entries.")
        if key == "loras":
            for item in value:
                if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item["path"].strip():
                    raise ValueError("Each LoRA needs a path.")
                _validate("LoRA scale", item.get("scale", 1), {"type": "number", "minimum": 0, "maximum": 4})


@cache
def editors(masked: bool) -> dict[str, Editor]:
    models = json.loads(MODELS.read_text(encoding="utf-8"))
    result = {}
    for mid, fields in models.items():
        mask = next((key for key in MASK_FIELDS if key in fields), None)
        if masked:
            if not mask:
                continue
            fields.pop("markup_image", None)
            if mid.startswith("bria/") and "images" in fields:
                fields["images"]["maxItems"] = 1
            if mid in {"black-forest-labs/flux-3.1-image/edit", "google/nano-banana-3/edit"}:
                fields.pop("aspect_ratio")
                fields["images"]["maxItems"] -= 1
            if mid.startswith("ideogram-ai/"):
                fields.pop("aspect_ratio")
                fields["reference_images"]["maxItems"] = 3
                if mid == "ideogram-ai/ideogram-v4.5/edit":
                    fields.pop("resolution")
        elif mask:
            if fields[mask].get("required"):
                continue
            del fields[mask]
        result[mid] = Editor(mid, fields)
    return result
