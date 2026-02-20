from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Show only name/address differences from comparison JSON output."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("output/organisaties_met_kvk.json"),
        help="Path to comparison JSON output.",
    )
    return parser.parse_args()


def as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def build_difference_record(record: dict[str, Any]) -> dict[str, Any] | None:
    name_match = record.get("nameMatch")
    bezoek_match = record.get("bezoekAdresMatch")
    post_match = record.get("postAdresMatch")

    differences: list[dict[str, Any]] = []
    if name_match is False:
        differences.append(
            {
                "veld": "naam",
                "roo": record.get("rooLabel"),
                "kvk": record.get("kvkNaam"),
            }
        )

    if bezoek_match is False:
        differences.append(
            {
                "veld": "bezoekadres",
                "rooRaw": record.get("rooBezoekAdressenRaw", []),
                "kvkRaw": record.get("kvkBezoekAdressenRaw", []),
            }
        )

    if post_match is False:
        differences.append(
            {
                "veld": "postadres",
                "rooRaw": record.get("rooPostAdressenRaw", []),
                "kvkRaw": record.get("kvkCorrespondentieAdressenRaw", []),
            }
        )

    if not differences:
        return None

    organisatie_naam = record.get("rooLabel") or record.get("kvkNaam")
    return {
        "TOOI-URI": record.get("organisatieUri"),
        "KVK-nummer": record.get("kvkNummer"),
        "organisatienaam": organisatie_naam,
        "verschillen": differences,
    }


def main() -> int:
    args = parse_args()
    with args.input.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    if not isinstance(payload, list):
        raise ValueError("Input JSON must be a list of records.")

    diff_records = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        diff_record = build_difference_record(item)
        if diff_record is not None:
            diff_records.append(diff_record)

    print(json.dumps(diff_records, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
