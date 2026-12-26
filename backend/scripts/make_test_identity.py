"""Create a structurally valid fake Egyptian-ID fixture for local demos."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from app.core.national_id import GOVERNORATE_CODES, NationalIdInfo, parse_national_id


def build_identity(
    *, date_of_birth: date = date(2000, 1, 1), gender: str = "male", governorate: str = "01"
) -> dict[str, str]:
    """Build a fake ID whose encoded date, governorate and gender validate."""
    if gender not in {"male", "female"}:
        raise ValueError("gender must be male or female")
    if governorate not in GOVERNORATE_CODES:
        raise ValueError("governorate must be a supported code")
    if not 1900 <= date_of_birth.year <= 2099:
        raise ValueError("date of birth must be between 1900 and 2099")
    if date_of_birth > date.today():
        raise ValueError("date of birth cannot be in the future")
    century = "2" if date_of_birth.year < 2000 else "3"
    gender_digit = "1" if gender == "male" else "2"
    national_id = (
        f"{century}{date_of_birth.year % 100:02d}{date_of_birth.month:02d}"
        f"{date_of_birth.day:02d}{governorate}001{gender_digit}1"
    )
    parsed = parse_national_id(national_id)
    if not isinstance(parsed, NationalIdInfo):
        raise ValueError("generated national ID did not pass the project validator")
    if parsed.date_of_birth != date_of_birth or parsed.gender.value != gender:
        raise ValueError("generated national ID does not match the selected identity")
    return {
        "full_name": "Synthetic Example",
        "date_of_birth": date_of_birth.isoformat(),
        "address": "1 Example Street, Cairo",
        "national_id": national_id,
        "gender": gender,
    }


def write_sample_jpegs(directory: Path) -> list[Path]:
    """Write illustrative, non-biometric images suitable for upload demos."""
    directory.mkdir(parents=True, exist_ok=True)
    id_path = directory / "synthetic-id-front.jpg"
    selfie_path = directory / "synthetic-selfie.jpg"

    card = Image.new("RGB", (720, 460), "#e8edf2")
    draw = ImageDraw.Draw(card)
    draw.rounded_rectangle((18, 18, 702, 442), radius=20, outline="#23364d", width=5)
    draw.rectangle((38, 48, 210, 260), fill="#bdcbd8", outline="#23364d", width=3)
    draw.text((250, 70), "SYNTHETIC TEST ID", fill="#23364d")
    draw.text((250, 125), "NOT A REAL DOCUMENT", fill="#23364d")
    draw.text((250, 180), "DEMO IMAGE ONLY", fill="#23364d")
    card.save(id_path, format="JPEG", quality=88)

    selfie = Image.new("RGB", (600, 600), "#dce7ee")
    draw = ImageDraw.Draw(selfie)
    draw.ellipse((190, 95, 410, 315), fill="#d8b49a", outline="#38546b", width=4)
    draw.rounded_rectangle((125, 330, 475, 590), radius=120, fill="#66839a")
    draw.text((175, 30), "SYNTHETIC DEMO IMAGE", fill="#23364d")
    selfie.save(selfie_path, format="JPEG", quality=88)
    return [id_path, selfie_path]


def seed_command(identity: dict[str, str]) -> str:
    """Return a PowerShell curl command for a fake government fixture."""
    payload: dict[str, Any] = {
        "national_id": identity["national_id"],
        "full_name": identity["full_name"],
        "date_of_birth": identity["date_of_birth"],
        "gender": identity["gender"],
        "registered_address": identity["address"],
    }
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (
        'curl.exe -X POST "$env:API_BASE_URL/admin/mock/gov-records" '
        '-H "Authorization: Bearer $env:ADMIN_TOKEN" '
        '-H "Content-Type: application/json" '
        f"--data-raw '{encoded}'"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date-of-birth", type=date.fromisoformat, default=date(2000, 1, 1))
    parser.add_argument("--gender", choices=("male", "female"), default="male")
    parser.add_argument("--governorate", default="01")
    parser.add_argument("--write-jpegs", type=Path)
    args = parser.parse_args()
    identity = build_identity(
        date_of_birth=args.date_of_birth, gender=args.gender, governorate=args.governorate
    )
    print(json.dumps(identity, ensure_ascii=False, indent=2))
    if args.write_jpegs:
        for path in write_sample_jpegs(args.write_jpegs):
            print(f"sample image: {path}")
    print("matching mock-government seed command:")
    print(seed_command(identity))


if __name__ == "__main__":
    main()
