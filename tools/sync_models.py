"""Rebuild the local editing catalog from a WaveSpeed GET /api/v3/models response."""

import argparse
import json
import os
import re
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
    if not re.fullmatch(r"[\w-][\w.-]*(?:/[\w-][\w.-]*)+", mid, re.ASCII):
        raise ValueError("Invalid model ID in WaveSpeed response.")
    endpoints = model["api_schema"]["api_schemas"]
    run = next(item for item in endpoints if item["type"] == "model_run")
    if run["method"] != "POST" or run["api_path"] != f"/api/v3/{mid}":
        raise ValueError(f"Unexpected endpoint for {mid}")
    schema = run["request_schema"]
    fields = schema["properties"]
    if not ({"image", "images"} & fields.keys() and {"prompt", "mask_image", "mask_url"} & fields.keys()):
        return None
    required = set(schema.get("required", []))
    if required - (fields.keys() - SKIP_FIELDS):
        raise ValueError(f"Unsupported required parameter on {mid}.")
    order = dict.fromkeys([*schema.get("x-order-properties", []), *fields])
    result = {}
    for key in order:
        if key in SKIP_FIELDS or key not in fields:
            continue
        field = fields[key]
        spec = {k: field[k] for k in KEEP if k in field}
        if key == "output_format":
            spec["enum"] = [v for v in spec["enum"] if v in ("png", "jpeg", "webp")]
            if not spec["enum"]:
                raise ValueError(f"No supported output formats for {mid}.")
        if key in required:
            spec["required"] = True
        result[key] = spec
    return result


def build_catalog(body: dict) -> dict:
    if body.get("code") != 200 or not isinstance(body.get("data"), list):
        raise ValueError("Expected a successful WaveSpeed List Models response.")
    models = {}
    for model in body["data"]:
        fields = simplify(model)
        if fields is None:
            continue
        mid = model["model_id"]
        if mid in models:
            raise ValueError(f"Duplicate editor in WaveSpeed response: {mid}.")
        models[mid] = fields
    if not any("mask_image" in fields or "mask_url" in fields for fields in models.values()):
        raise ValueError("Missing editing or mask schemas. Leaving the existing catalog untouched.")
    return models


def render(models: dict) -> str:
    # Keep each widget on one line so changes to model options are easy to review.
    blocks = []
    for mid, fields in sorted(models.items()):
        lines = [f"    {json.dumps(k)}: {json.dumps(v)}" for k, v in fields.items()]
        blocks.append("  " + json.dumps(mid) + ": {\n" + ",\n".join(lines) + "\n  }")
    return "{\n" + ",\n".join(blocks) + "\n}\n"


def bump_patch(project: Path) -> None:
    content = project.read_text(encoding="utf-8")
    version = re.search(r'^version = "(\d+\.\d+\.)(\d+)"$', content, re.MULTILINE)
    if not version:
        raise ValueError("Expected a major.minor.patch project version in pyproject.toml.")
    patch = str(int(version[2]) + 1)
    project.write_text(content[: version.start(2)] + patch + content[version.end(2) :], encoding="utf-8")
    print(f"Next Comfy Registry version: {version[1]}{patch}")


def update(body: dict, destination: Path, project: Path | None = None) -> None:
    models = build_catalog(body)
    old = json.loads(destination.read_text(encoding="utf-8")) if destination.exists() else {}
    removed = old.keys() - models.keys()
    # Fail closed if an incomplete response would drop a large part of the catalog.
    if len(removed) > len(old) * 0.1:
        raise ValueError(f"Refusing to remove {len(removed)} of {len(old)} editors. Check the List Models response.")
    added = models.keys() - old.keys()
    # Widget order is meaningful in saved ComfyUI workflows.
    changed = {mid for mid in models.keys() & old.keys() if list(models[mid].items()) != list(old[mid].items())}
    print(f"Checked {len(body['data'])} WaveSpeed models. Selected {len(models)} image editors.")
    if not (added or removed or changed):
        print("The bundled catalog is up to date.")
        return
    for label, ids in [("Added", added), ("Changed", changed), ("Removed", removed)]:
        if ids:
            print(f"- {label} ({len(ids)}) " + ", ".join(f"`{mid}`" for mid in sorted(ids)))
    content = render(models)
    if project is not None:
        bump_patch(project)
    destination.write_text(content, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-file", type=Path, help="Read a saved response instead of contacting WaveSpeed.")
    parser.add_argument("--bump-version", action="store_true", help="Increment the patch version on catalog changes.")
    args = parser.parse_args()
    if args.from_file:
        body = json.loads(args.from_file.read_text(encoding="utf-8"))
    else:
        key = os.environ.get("WAVESPEED_API_KEY", "").strip()
        if not key:
            parser.error("Set WAVESPEED_API_KEY or use --from-file.")
        req = Request("https://api.wavespeed.ai/api/v3/models")
        req.add_unredirected_header("Authorization", f"Bearer {key}")
        with urlopen(req, timeout=60) as response:
            body = json.load(response)
    update(body, DESTINATION, DESTINATION.parents[1] / "pyproject.toml" if args.bump_version else None)


if __name__ == "__main__":
    main()
