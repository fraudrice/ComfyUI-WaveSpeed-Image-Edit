"""ComfyUI IMAGE and MASK tensors to PNG, and WaveSpeed results back to tensors."""

from __future__ import annotations

from io import BytesIO

import numpy as np
import torch
from PIL import Image, ImageOps, UnidentifiedImageError


def split_batch(images: torch.Tensor | None) -> list[torch.Tensor]:
    if images is None:
        return []
    if images.ndim == 3:
        images = images.unsqueeze(0)
    if images.ndim != 4 or images.shape[-1] not in (1, 3, 4) or min(images.shape) < 1:
        raise ValueError("Expected a nonempty ComfyUI IMAGE batch [B, H, W, C].")
    return list(images.unbind())


def references(slots: dict | None) -> list[torch.Tensor]:
    # Numeric socket order matters for prompts that refer to e.g. image 2 and image 10.
    slots = slots or {}
    names = sorted(slots, key=lambda name: int(name.rsplit("_", 1)[1]))
    return [image for name in names for image in split_batch(slots[name])]


def edit_mask(mask: torch.Tensor, source: torch.Tensor, *, invert: bool) -> torch.Tensor:
    if mask is None:
        raise ValueError("Connect a MASK to select the area to edit.")
    if mask.ndim == 3 and mask.shape[0] == 1:
        mask = mask[0]
    if mask.ndim != 2 or not mask.numel():
        raise ValueError("Supply a single mask for the first source image.")
    mask = mask.detach().cpu().float()
    if mask.shape != source.shape[:2]:
        mask = torch.nn.functional.interpolate(mask[None, None], size=source.shape[:2], mode="nearest")[0, 0]
    selected = mask > 0.5
    if not selected.any():
        raise ValueError("The edit mask is empty. Select the area to change.")
    if selected.all():
        raise ValueError("Leave part of the image unselected, or use WaveSpeed Edit Image.")
    return (~selected if invert else selected).float()


def png(tensor: torch.Tensor) -> bytes:
    pixels = (tensor.detach().cpu().float().clamp(0, 1).numpy() * 255).round().astype(np.uint8)
    if pixels.ndim == 3 and pixels.shape[-1] == 1:
        pixels = pixels[..., 0]
    image = Image.fromarray(pixels)
    if image.mode == "L":
        image = image.convert("RGB")
    buf = BytesIO()
    image.save(buf, format="PNG", compress_level=4)
    return buf.getvalue()


def decode(data: bytes, size: tuple[int, int] | None = None) -> tuple[torch.Tensor, torch.Tensor]:
    """Return RGB and a ComfyUI transparency mask. Batch dimensions follow the first result."""
    try:
        with Image.open(BytesIO(data)) as raw:
            image = ImageOps.exif_transpose(raw)
            if size is not None and image.size != size:
                image = image.resize(size, Image.Resampling.LANCZOS)
            rgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0
            if "A" in image.getbands() or "transparency" in image.info:
                alpha = np.asarray(image.convert("RGBA").getchannel("A"), dtype=np.float32)
                mask = 1.0 - alpha / 255.0
            else:
                mask = np.zeros(rgb.shape[:2], dtype=np.float32)
            return torch.from_numpy(rgb), torch.from_numpy(mask)
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("WaveSpeed returned an unreadable image. Check the result in WaveSpeed History.") from exc
