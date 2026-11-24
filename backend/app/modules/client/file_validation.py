"""Server-side image validation and privacy-preserving normalisation.

The declared content type and filename are never trusted. Bytes are capped
while streaming, the real format comes from magic bytes, and only a metadata-
free, re-encoded JPEG is returned for storage.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from io import BytesIO

from fastapi import UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import Settings, get_settings
from app.core.errors import AppError, ErrorCode, FileErrorCode

_READ_CHUNK_BYTES = 64 * 1024
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE = b"\xff\xd8\xff"


class FileValidationError(AppError):
    """A rejected upload, carrying a stable machine-readable reason."""

    def __init__(self, reason: FileErrorCode) -> None:
        super().__init__(
            ErrorCode.INVALID_FILE,
            "The uploaded image failed validation.",
            status_code=400,
            details={"reason_code": reason.value},
        )
        self.reason = reason


@dataclass(frozen=True)
class ValidatedImage:
    """The normalised image bytes and non-PII indicators for one upload."""

    content: bytes
    content_type: str
    width: int
    height: int
    sha256: str
    detected_format: str
    indicators: dict[str, object]


@dataclass(frozen=True)
class ImageLimits:
    """One validation profile; ID and selfie settings stay independent."""

    max_bytes: int
    min_width: int
    min_height: int
    max_width: int
    max_height: int
    max_pixels: int
    max_aspect_ratio: float
    allowed_formats: tuple[str, ...]


def detect_image_format(raw: bytes) -> str:
    """Return the real image format from magic bytes, ignoring metadata."""
    if raw.startswith(_JPEG_SIGNATURE):
        return "JPEG"
    if raw.startswith(_PNG_SIGNATURE):
        return "PNG"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "WEBP"
    raise FileValidationError(FileErrorCode.UNSUPPORTED_FORMAT)


async def _read_limited(upload: UploadFile, max_bytes: int) -> bytes:
    """Read at most ``max_bytes`` without buffering an unbounded request body."""
    chunks: list[bytes] = []
    total = 0
    while chunk := await upload.read(_READ_CHUNK_BYTES):
        total += len(chunk)
        if total > max_bytes:
            raise FileValidationError(FileErrorCode.TOO_LARGE)
        chunks.append(chunk)
    if total == 0:
        raise FileValidationError(FileErrorCode.REQUIRED)
    return b"".join(chunks)


def _normalise(raw: bytes, limits: ImageLimits, image_format: str) -> ValidatedImage:
    """Decode, check and re-encode an image as metadata-free JPEG."""
    # Pillow's own decompression-bomb guard is process-wide; the explicit
    # per-profile pixel check below remains the authoritative application rule.
    Image.MAX_IMAGE_PIXELS = max(Image.MAX_IMAGE_PIXELS or 0, limits.max_pixels)
    try:
        with Image.open(BytesIO(raw)) as source:
            if source.format != image_format:
                raise FileValidationError(FileErrorCode.UNSUPPORTED_FORMAT)
            if getattr(source, "is_animated", False) or getattr(source, "n_frames", 1) > 1:
                raise FileValidationError(FileErrorCode.ANIMATED)

            oriented = ImageOps.exif_transpose(source)
            width, height = oriented.size
            pixel_count = width * height
            if pixel_count > limits.max_pixels:
                raise FileValidationError(FileErrorCode.PIXELS_EXCEEDED)
            if not (
                limits.min_width <= width <= limits.max_width
                and limits.min_height <= height <= limits.max_height
            ):
                raise FileValidationError(FileErrorCode.DIMENSIONS_INVALID)
            aspect = max(width / height, height / width)
            if aspect > limits.max_aspect_ratio:
                raise FileValidationError(FileErrorCode.ASPECT_RATIO_INVALID)

            rgb = _to_rgb(oriented)
            # Decode fully here so truncated/corrupt payloads fail before any
            # encrypted bytes are written.
            rgb.load()
            output = BytesIO()
            rgb.save(output, format="JPEG", quality=90, optimize=True)
    except FileValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise FileValidationError(FileErrorCode.PIXELS_EXCEEDED) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise FileValidationError(FileErrorCode.CORRUPT) from exc

    content = output.getvalue()
    return ValidatedImage(
        content=content,
        content_type="image/jpeg",
        width=width,
        height=height,
        sha256=hashlib.sha256(content).hexdigest(),
        detected_format=image_format,
        indicators={
            "size_bytes": len(content),
            "detected_format": image_format,
            "normalized_format": "JPEG",
            "width": width,
            "height": height,
            "pixel_count": pixel_count,
        },
    )


def _to_rgb(image: Image.Image) -> Image.Image:
    """Flatten transparency onto white and return an RGB image."""
    if image.mode in {"RGBA", "LA"} or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def _document_limits(config: Settings) -> ImageLimits:
    return ImageLimits(
        max_bytes=config.document_max_upload_bytes,
        min_width=config.document_min_width,
        min_height=config.document_min_height,
        max_width=config.document_max_width,
        max_height=config.document_max_height,
        max_pixels=config.document_max_pixels,
        max_aspect_ratio=config.document_max_aspect_ratio,
        allowed_formats=tuple(value.upper() for value in config.document_allowed_formats),
    )


def _selfie_limits(config: Settings) -> ImageLimits:
    return ImageLimits(
        max_bytes=config.selfie_max_upload_bytes,
        min_width=config.selfie_min_width,
        min_height=config.selfie_min_height,
        max_width=config.selfie_max_width,
        max_height=config.selfie_max_height,
        max_pixels=config.selfie_max_pixels,
        max_aspect_ratio=config.selfie_max_aspect_ratio,
        allowed_formats=tuple(value.upper() for value in config.selfie_allowed_formats),
    )


async def _validate(upload: UploadFile, limits: ImageLimits) -> ValidatedImage:
    raw = await _read_limited(upload, limits.max_bytes)
    image_format = detect_image_format(raw)
    if image_format not in limits.allowed_formats:
        raise FileValidationError(FileErrorCode.UNSUPPORTED_FORMAT)
    return _normalise(raw, limits, image_format)


async def validate_image_upload(
    upload: UploadFile, *, settings: Settings | None = None
) -> ValidatedImage:
    """Validate an ID-document image and return metadata-free JPEG bytes."""
    config = settings or get_settings()
    return await _validate(upload, _document_limits(config))


async def validate_selfie_upload(
    upload: UploadFile, *, settings: Settings | None = None
) -> ValidatedImage:
    """Validate one selfie using its own, independent upload limits."""
    config = settings or get_settings()
    return await _validate(upload, _selfie_limits(config))
