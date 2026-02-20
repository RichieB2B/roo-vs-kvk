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
    parser.add_argument(
        "--format",
        choices=["table", "json"],
        default="table",
        help="Output format (default: table).",
    )
    return parser.parse_args()


def build_difference_record(record: dict[str, Any]) -> dict[str, Any] | None:
    name_match = record.get("nameMatch")
    bezoek_match = record.get("bezoekAdresMatch")
    post_match = record.get("postAdresMatch")
    comparison_status = record.get("comparisonStatus")

    differences: list[dict[str, Any]] = []
    if comparison_status == "kvk_not_found":
        differences.append(
            {
                "veld": "kvk_not_found",
                "roo": record.get("rooLabel"),
                "kvk": "Niet gevonden in KVK basisprofiel",
            }
        )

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
                "rooNorm": record.get("rooBezoekAdresNorm", []),
                "kvkNorm": record.get("kvkBezoekAdresNorm", []),
                "rooRaw": record.get("rooBezoekAdressenRaw", []),
                "kvkRaw": record.get("kvkBezoekAdressenRaw", []),
            }
        )

    if post_match is False:
        differences.append(
            {
                "veld": "postadres",
                "rooNorm": record.get("rooPostAdresNorm", []),
                "kvkNorm": record.get("kvkCorrespondentieAdresNorm", []),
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


def _to_cell(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if value is None:
        return ""
    return str(value)


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def _list_diff(left: list[str], right: list[str]) -> list[str]:
    right_set = set(right)
    return [item for item in left if item not in right_set]


def render_table(diff_records: list[dict[str, Any]]) -> str:
    headers = ["TOOI-URI", "KVK-nummer", "organisatienaam", "verschil", "ROO", "KVK"]
    rows: list[list[str]] = []

    for record in diff_records:
        base = [
            _to_cell(record.get("TOOI-URI")),
            _to_cell(record.get("KVK-nummer")),
            _to_cell(record.get("organisatienaam")),
        ]
        for difference in record.get("verschillen", []):
            if not isinstance(difference, dict):
                continue
            if difference.get("veld") in {"naam", "kvk_not_found"}:
                rows.append(
                    base
                    + [
                        _to_cell(difference.get("veld")),
                        _to_cell(difference.get("roo")),
                        _to_cell(difference.get("kvk")),
                    ]
                )
            else:
                roo_norm = _as_str_list(difference.get("rooNorm"))
                kvk_norm = _as_str_list(difference.get("kvkNorm"))
                roo_only = _list_diff(roo_norm, kvk_norm)
                kvk_only = _list_diff(kvk_norm, roo_norm)
                rows.append(
                    base
                    + [
                        _to_cell(difference.get("veld")),
                        _to_cell(roo_only),
                        _to_cell(kvk_only),
                    ]
                )

    if not rows:
        return "Geen verschillen gevonden."

    widths = [
        max(len(headers[i]), max(len(row[i]) for row in rows))
        for i in range(len(headers))
    ]
    sep = "-+-".join("-" * width for width in widths)
    header_line = " | ".join(headers[i].ljust(widths[i]) for i in range(len(headers)))
    row_lines = [
        " | ".join(row[i].ljust(widths[i]) for i in range(len(headers)))
        for row in rows
    ]
    return "\n".join([header_line, sep, *row_lines])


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

    if args.format == "json":
        print(json.dumps(diff_records, ensure_ascii=False, indent=2))
    else:
        print(render_table(diff_records))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
