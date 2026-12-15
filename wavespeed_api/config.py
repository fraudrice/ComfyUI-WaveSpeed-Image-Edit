"""Server-side key storage compatible with the official WaveSpeed pack."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from aiohttp import web

CONFIG = Path(__file__).resolve().parents[1] / "config.json"
ROUTE = "/wavespeed-image-edit/config"


def _load() -> dict:
    if not CONFIG.is_file():
        return {}
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        raise TypeError(f"Could not read {CONFIG}. Check the JSON format and permissions.")
    return data


def _official_key() -> str | None:
    # Reuse the loaded Predictor's config reader, even if the user renamed its install folder.
    mappings = getattr(sys.modules.get("nodes"), "NODE_CLASS_MAPPINGS", {})
    predictor = mappings.get("WaveSpeedAIPredictor")
    if predictor is not None:
        module = sys.modules.get(predictor.__module__)
        reader = getattr(module, "get_api_key_from_config", None)
        if reader:
            return reader()
    return None


def api_key() -> str:
    key = os.getenv("WAVESPEED_API_KEY", "").strip() or _official_key() or _load().get("api_key")
    if not isinstance(key, str) or not key.strip():
        raise ValueError(
            "Create a key at https://wavespeed.ai/accesskey and enter it in Settings → WaveSpeed → WaveSpeed API Key, "
            f'set WAVESPEED_API_KEY, or put {{"api_key": "..."}} in {CONFIG}.'
        )
    return key.strip()


def _save(key: str):
    data = _load()
    if key:
        data["api_key"] = key
    else:
        data.pop("api_key", None)
    # Atomic replacement, owner-only permissions on POSIX, preserve unrelated settings.
    path = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=CONFIG.parent, delete=False, encoding="utf-8") as tmp:
            path = Path(tmp.name)
            json.dump(data, tmp, indent=2)
        path.replace(CONFIG)
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


def register(routes):
    @routes.get(ROUTE)
    async def status(request):
        try:
            return web.json_response(
                {
                    "environment": bool(os.getenv("WAVESPEED_API_KEY", "").strip()),
                    "configured": bool(_load().get("api_key")),
                }
            )
        except TypeError:
            raise web.HTTPBadRequest(text="Check the WaveSpeed Image Edit config.json file.") from None

    @routes.post(ROUTE)
    async def update(request):
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            data = await request.json()
            key = data.get("api_key") if isinstance(data, dict) else None
            if not isinstance(key, str) or "\n" in key or "\r" in key:
                raise web.HTTPBadRequest(text="Invalid API key.")
            _save(key.strip())
        except (TypeError, ValueError, OSError):
            raise web.HTTPBadRequest(
                text="Could not update WaveSpeed Image Edit config.json. Check format and permissions."
            ) from None
        return web.json_response({"configured": bool(key.strip())})
