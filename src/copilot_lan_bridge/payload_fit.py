"""Fit Chat Completions payloads under Copilot's upstream request size limit."""

from __future__ import annotations

import base64
import copy
import io
import json
from typing import Any

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover - optional fallback when Pillow is unavailable
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

CHAT_COMPLETIONS_MAX_BYTES = 5 * 1024 * 1024
CHAT_COMPLETIONS_TARGET_BYTES = CHAT_COMPLETIONS_MAX_BYTES - 128 * 1024

_COMPRESSION_PROFILES: tuple[tuple[int, int, str, str], ...] = (
    (1400, 78, "JPEG", "image/jpeg"),
    (1200, 72, "JPEG", "image/jpeg"),
    (1024, 65, "JPEG", "image/jpeg"),
    (896, 58, "JPEG", "image/jpeg"),
    (768, 50, "JPEG", "image/jpeg"),
    (640, 42, "JPEG", "image/jpeg"),
    (512, 36, "JPEG", "image/jpeg"),
    (384, 30, "JPEG", "image/jpeg"),
)

_OMITTED_IMAGE_NOTICE = "[Earlier image omitted to stay within GitHub Copilot's 5 MiB /chat/completions request limit.]"


def serialized_json_size(body: dict[str, Any]) -> int:
    return len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _iter_data_image_parts(body: dict[str, Any]) -> list[tuple[int, int, dict[str, Any]]]:
    found: list[tuple[int, int, dict[str, Any]]] = []
    messages = body.get("messages")
    if not isinstance(messages, list):
        return found
    for msg_idx, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part_idx, part in enumerate(content):
            if not isinstance(part, dict) or part.get("type") != "image_url":
                continue
            image_url = part.get("image_url")
            if not isinstance(image_url, dict):
                continue
            url = image_url.get("url")
            if isinstance(url, str) and url.startswith("data:image/") and ";base64," in url:
                found.append((msg_idx, part_idx, part))
    return found


def _reencode_data_url(data_url: str, *, max_side: int, quality: int, fmt: str, mime: str) -> str | None:
    if Image is None or ImageOps is None:
        return None
    try:
        _, encoded = data_url.split(",", 1)
        raw = base64.b64decode(encoded)
        with Image.open(io.BytesIO(raw)) as opened:
            image = ImageOps.exif_transpose(opened)
            if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
                rgba = image.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.getchannel("A"))
                image = background
            elif image.mode != "RGB":
                image = image.convert("RGB")
            image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, format=fmt, quality=quality, optimize=True)
        candidate = f"data:{mime};base64,{base64.b64encode(buffer.getvalue()).decode('ascii')}"
    except Exception:
        return None
    return candidate if len(candidate) < len(data_url) else None


def fit_chat_payload(
    body: dict[str, Any],
    *,
    target_bytes: int = CHAT_COMPLETIONS_TARGET_BYTES,
) -> dict[str, Any]:
    """Return a Chat Completions body shrunk to fit under target_bytes when possible."""
    if serialized_json_size(body) <= target_bytes:
        return body

    fitted = copy.deepcopy(body)
    image_parts = _iter_data_image_parts(fitted)
    if not image_parts:
        return fitted

    # Keep originals so each progressively stronger pass re-encodes from the source pixels.
    originals = [part["image_url"]["url"] for _, _, part in image_parts]

    for max_side, quality, fmt, mime in _COMPRESSION_PROFILES:
        for (_, _, part), original in zip(image_parts, originals):
            smaller = _reencode_data_url(original, max_side=max_side, quality=quality, fmt=fmt, mime=mime)
            if smaller is not None:
                part["image_url"]["url"] = smaller
        if serialized_json_size(fitted) <= target_bytes:
            return fitted

    # Still over budget (for example, dozens of images in a long session):
    # drop the oldest historical images first while preserving the newest ones.
    messages = fitted["messages"]
    for msg_idx, part_idx, _ in image_parts:
        content = messages[msg_idx]["content"]
        content[part_idx] = {"type": "text", "text": _OMITTED_IMAGE_NOTICE}
        if serialized_json_size(fitted) <= target_bytes:
            return fitted

    return fitted
