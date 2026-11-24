"""Step 5 image validation and metadata-stripping tests."""

from __future__ import annotations

from io import BytesIO

import pytest
from fastapi import UploadFile
from PIL import Image

from app.core.config import Settings, get_settings
from app.core.errors import ErrorCode, FileErrorCode
from app.modules.client.file_validation import (
    FileValidationError,
    validate_image_upload,
    validate_selfie_upload,
)


def _upload(
    data: bytes, *, filename: str = "photo.jpg", content_type: str = "image/jpeg"
) -> UploadFile:
    from starlette.datastructures import Headers

    return UploadFile(
        file=BytesIO(data),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


def _image(
    image_format: str = "JPEG",
    size: tuple[int, int] = (640, 480),
    *,
    exif: bool = False,
) -> bytes:
    image = Image.new("RGB", size, "navy")
    buffer = BytesIO()
    save_kwargs: dict[str, object] = {}
    if exif:
        metadata = Image.Exif()
        metadata[270] = "GPS-LAT-SECRET"
        metadata[274] = 6
        gps = metadata.get_ifd(34853)
        gps[1] = "N"
        save_kwargs["exif"] = metadata
    image.save(buffer, format=image_format, **save_kwargs)
    return buffer.getvalue()


def _settings(**overrides: object) -> Settings:
    return get_settings().model_copy(update=overrides)


@pytest.mark.parametrize("image_format", ["JPEG", "PNG", "WEBP"])
async def test_valid_jpeg_png_and_webp_are_normalised_to_jpeg(image_format: str) -> None:
    """All three supported formats produce a metadata-free JPEG."""
    result = await validate_image_upload(_upload(_image(image_format)))

    assert result.detected_format == image_format
    assert result.content_type == "image/jpeg"
    assert result.content.startswith(b"\xff\xd8\xff")
    assert result.width == 640 and result.height == 480
    assert result.sha256
    with Image.open(BytesIO(result.content)) as normalised:
        assert normalised.format == "JPEG"
        assert not dict(normalised.getexif())


async def test_fake_extension_and_content_type_do_not_change_detection() -> None:
    """Magic bytes win over client-controlled metadata."""
    png = _image("PNG")
    result = await validate_image_upload(
        _upload(png, filename="invoice.pdf", content_type="application/pdf")
    )
    assert result.detected_format == "PNG"
    assert result.indicators["detected_format"] == "PNG"


async def test_oversized_upload_is_rejected_while_streaming() -> None:
    """The hard cap is enforced before the whole body is accepted."""
    with pytest.raises(FileValidationError) as error:
        await validate_image_upload(
            _upload(_image()), settings=_settings(document_max_upload_bytes=64)
        )
    assert error.value.reason is FileErrorCode.TOO_LARGE
    assert error.value.code is ErrorCode.INVALID_FILE


async def test_decompression_bomb_is_rejected() -> None:
    """A small compressed file that expands beyond the pixel cap is refused."""
    bomb = _image("PNG", size=(2000, 2000))
    with pytest.raises(FileValidationError) as error:
        await validate_image_upload(
            _upload(bomb),
            settings=_settings(
                document_max_pixels=1000, document_min_width=1, document_min_height=1
            ),
        )
    assert error.value.reason is FileErrorCode.PIXELS_EXCEEDED


async def test_truncated_and_non_image_payloads_are_rejected() -> None:
    """Corrupt images and arbitrary bytes never reach storage."""
    truncated = _image("PNG")[:40]
    with pytest.raises(FileValidationError) as first:
        await validate_image_upload(_upload(truncated))
    assert first.value.reason in {FileErrorCode.CORRUPT, FileErrorCode.UNSUPPORTED_FORMAT}

    with pytest.raises(FileValidationError) as second:
        await validate_image_upload(_upload(b"<!doctype html><script>alert(1)</script>"))
    assert second.value.reason is FileErrorCode.UNSUPPORTED_FORMAT


async def test_animated_webp_is_rejected() -> None:
    """Animation frames are not valid static ID documents."""
    frames = [Image.new("RGB", (400, 300), "red"), Image.new("RGB", (400, 300), "blue")]
    buffer = BytesIO()
    frames[0].save(
        buffer, format="WEBP", save_all=True, append_images=frames[1:], duration=100, loop=0
    )
    with pytest.raises(FileValidationError) as error:
        await validate_image_upload(_upload(buffer.getvalue()))
    assert error.value.reason is FileErrorCode.ANIMATED


@pytest.mark.parametrize(
    ("size", "overrides", "expected"),
    [
        ((100, 100), {}, FileErrorCode.DIMENSIONS_INVALID),
        ((9000, 400), {}, FileErrorCode.DIMENSIONS_INVALID),
        ((3000, 300), {}, FileErrorCode.ASPECT_RATIO_INVALID),
    ],
)
async def test_dimension_and_aspect_bounds(
    size: tuple[int, int], overrides: dict[str, object], expected: FileErrorCode
) -> None:
    """Minimum, maximum and extreme-ratio checks are independent."""
    with pytest.raises(FileValidationError) as error:
        await validate_image_upload(
            _upload(_image("PNG", size=size)), settings=_settings(**overrides)
        )
    assert error.value.reason is expected


async def test_exif_orientation_gps_and_metadata_are_stripped() -> None:
    """EXIF orientation is applied, then all EXIF/GPS bytes are discarded."""
    source = _image("JPEG", size=(600, 400), exif=True)
    with Image.open(BytesIO(source)) as original:
        assert original.getexif().get(274) == 6
        assert 34853 in original.getexif()

    result = await validate_image_upload(_upload(source))

    assert (result.width, result.height) == (400, 600)
    assert b"GPS-LAT-SECRET" not in result.content
    with Image.open(BytesIO(result.content)) as normalised:
        assert not dict(normalised.getexif())
        assert 34853 not in normalised.getexif()


async def test_selfie_validation_is_independent_from_id_upload_limits() -> None:
    """Selfie validation reads only ``SELFIE_*`` settings."""
    result = await validate_selfie_upload(
        _upload(_image("PNG")),
        settings=_settings(document_max_upload_bytes=1, document_min_width=9000),
    )
    assert result.detected_format == "PNG"
    assert result.content.startswith(b"\xff\xd8\xff")


def _animated_webp() -> bytes:
    frames = [Image.new("RGB", (400, 300), "red"), Image.new("RGB", (400, 300), "blue")]
    buffer = BytesIO()
    frames[0].save(
        buffer, format="WEBP", save_all=True, append_images=frames[1:], duration=100, loop=0
    )
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("payload", "overrides", "expected"),
    [
        (b"", {}, FileErrorCode.REQUIRED),
        (_image("PNG"), {"selfie_max_upload_bytes": 64}, FileErrorCode.TOO_LARGE),
        (_image("PNG"), {"selfie_allowed_formats": ["JPEG"]}, FileErrorCode.UNSUPPORTED_FORMAT),
        (_image("PNG")[:40], {}, FileErrorCode.CORRUPT),
        (_animated_webp(), {}, FileErrorCode.ANIMATED),
        (_image("PNG", size=(100, 100)), {}, FileErrorCode.DIMENSIONS_INVALID),
        (
            _image("PNG", size=(2000, 2000)),
            {"selfie_max_pixels": 1000},
            FileErrorCode.PIXELS_EXCEEDED,
        ),
        (_image("PNG", size=(3000, 300)), {}, FileErrorCode.ASPECT_RATIO_INVALID),
    ],
)
async def test_selfie_validation_rejects_every_hardening_reason(
    payload: bytes, overrides: dict[str, object], expected: FileErrorCode
) -> None:
    """The selfie profile enforces every Step 5-style image rule."""
    with pytest.raises(FileValidationError) as error:
        await validate_selfie_upload(_upload(payload), settings=_settings(**overrides))
    assert error.value.code is ErrorCode.INVALID_FILE
    assert error.value.reason is expected
