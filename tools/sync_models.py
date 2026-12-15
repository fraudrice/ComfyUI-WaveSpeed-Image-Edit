"""Rebuild the local editing catalog from a WaveSpeed GET /api/v3/models response."""

import argparse
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

DESTINATION = Path(__file__).resolve().parents[1] / "wavespeed_api" / "models.json"

# A few editors are listed outside WaveSpeed's image-to-image category.
EXTRA_EDITORS = {
    "bria/eraser",
    "bria/fibo/image-blend",
    "bria/generate-background",
    "wavespeed-ai/flux-v1-pro/erase",
    "wavespeed-ai/image-eraser",
    "wavespeed-ai/step1x-edit",
}
SKIP_FIELDS = {"hf_api_token", "enable_sync_mode", "enable_base64_output", "frame_count", "frame_duration_ms"}
KEEP = ("type", "enum", "default", "minimum", "maximum", "maxLength", "minItems", "maxItems")


def simplify(model: dict) -> dict | None:
    mid = model["model_id"]
    if model.get("type") != "image-to-image" and mid not in EXTRA_EDITORS:
        return None
    if mid.endswith(("/long-image", "/image-to-vector")):
        return None
    endpoints = model["api_schema"]["api_schemas"]
    run = next(item for item in endpoints if item["type"] == "model_run")
    if run["method"] != "POST" or run["api_path"] != f"/api/v3/{mid}":
        raise ValueError(f"Unexpected endpoint for {mid}")
    schema = run["request_schema"]
    fields = schema["properties"]
    if not ({"image", "images"} & fields.keys() and {"prompt", "mask_image", "mask_url"} & fields.keys()):
        return None
    order = dict.fromkeys([*schema.get("x-order-properties", []), *fields])
    result = {}
    for key in order:
        if key in SKIP_FIELDS or key not in fields:
            continue
        field = fields[key]
        spec = {k: field[k] for k in KEEP if k in field}
        if key == "output_format":
            spec["enum"] = [v for v in spec["enum"] if v in ("png", "jpeg", "webp")]
        if key in schema.get("required", []):
            spec["required"] = True
        result[key] = spec
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-file", type=Path, help="Read a saved response instead of contacting WaveSpeed.")
    args = parser.parse_args()
    if args.from_file:
        body = json.loads(args.from_file.read_text(encoding="utf-8"))
    else:
        key = os.environ.get("WAVESPEED_API_KEY", "").strip()
        if not key:
            parser.error("Set WAVESPEED_API_KEY or use --from-file.")
        req = Request("https://api.wavespeed.ai/api/v3/models", headers={"Authorization": f"Bearer {key}"})
        with urlopen(req, timeout=60) as response:
            body = json.load(response)
    if body.get("code") != 200 or not isinstance(body.get("data"), list):
        raise ValueError("Expected a successful WaveSpeed List Models response.")
    models = {m["model_id"]: fields for m in body["data"] if (fields := simplify(m))}
    if not models or not any("mask_image" in fields for fields in models.values()):
        raise ValueError("Missing editing or mask schemas. Leaving the existing catalog untouched.")
    # Keep each widget on one line so changes to model options are easy to review.
    blocks = []
    for mid, fields in sorted(models.items()):
        lines = [f"    {json.dumps(k)}: {json.dumps(v)}" for k, v in fields.items()]
        blocks.append("  " + json.dumps(mid) + ": {\n" + ",\n".join(lines) + "\n  }")
    DESTINATION.write_text("{\n" + ",\n".join(blocks) + "\n}\n", encoding="utf-8")
    print(f"Wrote {len(models)} editors to {DESTINATION}. Review changes and run the offline checks.")


if __name__ == "__main__":
    main()
