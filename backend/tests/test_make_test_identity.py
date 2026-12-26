from datetime import date

from PIL import Image
from scripts.make_test_identity import build_identity, write_sample_jpegs

from app.core.national_id import NationalIdInfo, parse_national_id


def test_generated_identity_matches_project_national_id_validator() -> None:
    identity = build_identity(date_of_birth=date(2000, 1, 1), gender="male")
    parsed = parse_national_id(identity["national_id"])

    assert isinstance(parsed, NationalIdInfo)
    assert parsed.date_of_birth.isoformat() == identity["date_of_birth"]
    assert parsed.gender.value == identity["gender"]
    assert len(identity["national_id"]) == 14


def test_sample_jpegs_are_written_as_decodable_images(tmp_path) -> None:
    paths = write_sample_jpegs(tmp_path / "samples")

    assert len(paths) == 2
    for path in paths:
        with Image.open(path) as image:
            assert image.format == "JPEG"
            assert image.width >= 300
            assert image.height >= 300
