"""Authenticated WaveSpeed v3 requests and separate, unauthenticated media transfers."""

from __future__ import annotations

import asyncio
import logging
import time
from urllib.parse import quote

import aiohttp
from yarl import URL

API = "https://api.wavespeed.ai/api/v3"
RETRYABLE = {429, 500, 502, 503, 504}
TERMINAL = {"failed", "cancelled", "canceled", "timeout", "deleted"}
log = logging.getLogger("ComfyUI-WaveSpeed-Image-Edit")


class WaveSpeedError(RuntimeError):
    pass


def check_interrupt():
    from comfy.model_management import throw_exception_if_processing_interrupted

    throw_exception_if_processing_interrupted()


async def wait(seconds: float):
    end = time.monotonic() + seconds
    while (remaining := end - time.monotonic()) > 0:
        check_interrupt()
        await asyncio.sleep(min(remaining, 0.5))


def media_url(value: str) -> URL:
    # A signed storage URL must be used byte-for-byte, including escaped query parameters.
    try:
        url = URL(value, encoded=True)
        if url.scheme == "https" and url.host and url.user is None:
            return url
    except (TypeError, ValueError):
        pass
    raise WaveSpeedError("WaveSpeed returned an invalid media URL.")


def _message(body: dict) -> str:
    error = body.get("error") or body.get("message") or body.get("status") or "Unknown error"
    if isinstance(error, dict):
        error = error.get("message") or error.get("code") or error
    return str(error)[:500]


class Client:
    def __init__(self, session: aiohttp.ClientSession, key: str, node_id: str | None = None):
        self.session = session
        self.key = key
        self.node_id = node_id

    def progress(self, message: str):
        if self.node_id is not None:
            from server import PromptServer

            send = getattr(PromptServer.instance, "send_progress_text", None)
            if send:
                send(f"WaveSpeed: {message}", self.node_id)

    async def _request(self, method: str, url: URL, *, api=False, **kwargs):
        # Never repeat a POST. If submission failed in transit it may already have been billed.
        if api:
            kwargs["headers"] = {"Authorization": f"Bearer {self.key}"}
        failures = 0
        while True:
            check_interrupt()
            retry_after = ""
            try:
                async with self.session.request(method, url, allow_redirects=False, **kwargs) as response:
                    status = response.status
                    if method == "GET" and status in RETRYABLE:
                        retry_after = response.headers.get("Retry-After", "")
                        reason = f"HTTP {status}"
                    elif api:
                        try:
                            body = await response.json(content_type=None)
                        except (ValueError, UnicodeError):
                            body = None
                        if not isinstance(body, dict):
                            raise WaveSpeedError(f"WaveSpeed returned invalid JSON (HTTP {status}).")
                        code = body.get("code", status)
                        if not 200 <= status < 300 or code != 200:
                            raise WaveSpeedError(f"WaveSpeed (HTTP {status}, code {code}): {_message(body)}")
                        if not isinstance(body.get("data"), dict):
                            raise WaveSpeedError("Missing data in WaveSpeed response.")
                        return body["data"]
                    elif not 200 <= status < 300:
                        raise WaveSpeedError(f"WaveSpeed media transfer failed (HTTP {status}).")
                    else:
                        return await response.read()
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                # aiohttp exception strings may contain signed URLs.
                reason = type(exc).__name__
            if method != "GET" or (not api and failures >= 3):
                raise WaveSpeedError(f"WaveSpeed {method} failed ({reason}).") from None
            failures += 1
            delay = max(2, int(retry_after)) if retry_after.isdigit() else 2 ** min(failures, 5)
            await wait(delay)

    async def upload(self, png: bytes) -> str:
        if len(png) > 200 * 1024 * 1024:
            raise ValueError("PNG exceeds WaveSpeed's 200 MB upload limit.")
        ticket = await self._request(
            "POST",
            URL(f"{API}/media/uploads"),
            api=True,
            json={"filename": "image.png", "content_type": "image/png", "size": len(png)},
        )
        upload = ticket.get("upload")
        if not isinstance(upload, dict) or upload.get("method") != "PUT":
            raise WaveSpeedError("WaveSpeed did not return a PUT upload ticket.")
        url = media_url(upload.get("url"))
        media_url(ticket.get("download_url"))
        await self._request("PUT", url, data=png, headers=upload.get("headers", {}))
        return ticket["download_url"]

    async def _poll(self, task_id: str, task: dict) -> list[str]:
        started = time.monotonic()
        while True:
            status = task.get("status", "created")
            if status == "completed":
                outputs = task.get("outputs")
                if not isinstance(outputs, list) or not outputs:
                    raise WaveSpeedError(f"WaveSpeed task {task_id} completed without images.")
                urls = [item.get("url") if isinstance(item, dict) else item for item in outputs]
                for url in urls:
                    media_url(url)
                return urls
            if status in TERMINAL:
                raise WaveSpeedError(f"WaveSpeed task {task_id} {status}: {_message(task)}")
            self.progress(f"{status} ({time.monotonic() - started:.0f}s)")
            await wait(2)
            task = await self._request("GET", URL(f"{API}/predictions/{quote(task_id, safe='')}/result"), api=True)

    async def run(self, model_id: str, payload: dict, timeout: int) -> list[str]:
        self.progress("submitting edit")
        try:
            task = await self._request("POST", URL(f"{API}/{model_id}"), api=True, json=payload)
            task_id = task.get("id")
            if not isinstance(task_id, str) or not task_id:
                raise WaveSpeedError("WaveSpeed did not return a task ID.")
        except WaveSpeedError as exc:
            raise WaveSpeedError(
                f"{exc} Check WaveSpeed History before resubmitting to avoid duplicate charges."
            ) from exc
        log.info("WaveSpeed %s task %s", model_id, task_id)
        try:
            return await asyncio.wait_for(self._poll(task_id, task), timeout)
        except asyncio.TimeoutError:
            raise WaveSpeedError(
                f"Stopped waiting for WaveSpeed task {task_id} after {timeout}s. It may still finish and be billed."
            ) from None

    async def download(self, url: str) -> bytes:
        return await self._request("GET", media_url(url))
