from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from retryhttp import retry

BASE_URL = "https://api-organisaties.overheid.nl"
KVK_PATTERN = re.compile(r"^\d{8}$")


@dataclass(slots=True)
class Stats:
    total_organisations: int = 0
    identification_success: int = 0
    with_kvk: int = 0
    without_kvk: int = 0
    errors: int = 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find all current organisations with a kvkNummer."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of organisations to process.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=15,
        help="Number of concurrent identification requests.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("output"),
        help="Directory for JSON and CSV output files.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Console log level.",
    )
    return parser.parse_args()


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)s %(levelname)s %(message)s",
    )



@retry(max_attempt_number=5, server_error_codes=(500, 502, 503, 504))
async def get_json_with_retry(client: httpx.AsyncClient, url: str) -> Any:
    response = await client.get(url)
    response.raise_for_status()
    return response.json()


async def fetch_organisations(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    url = f"{BASE_URL}/v1/overheidsorganisaties"
    payload = await get_json_with_retry(client, url)
    if not isinstance(payload, list):
        raise ValueError("Unexpected payload for /v1/overheidsorganisaties")
    return payload


def identification_url(organisatie_uri: str) -> str:
    encoded_uri = quote(organisatie_uri, safe="")
    return f"{BASE_URL}/v1/overheidsorganisaties/{encoded_uri}/identificatie"


def to_output_record(ident_data: dict[str, Any], organisation_type: str | None) -> dict[str, Any]:
    return {
        "uri": ident_data.get("uri"),
        "label": ident_data.get("label"),
        "kvkNummer": ident_data.get("kvkNummer"),
        "organisatiecode": ident_data.get("organisatiecode"),
        "type": organisation_type,
        "btwNummer": ident_data.get("btwNummer"),
        "oin": ident_data.get("oin"),
        "systeemId": ident_data.get("systeemId"),
    }


async def fetch_identification(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    organisation: dict[str, Any],
    stats: Stats,
) -> dict[str, Any] | None:
    uri = organisation.get("uri")
    if not uri:
        logging.warning("Skipping organisation without uri: %s", organisation)
        stats.errors += 1
        return None

    try:
        async with semaphore:
            ident_data = await get_json_with_retry(client, identification_url(uri))
    except httpx.HTTPStatusError as error:
        # 404 means no identification resource for this organisation.
        if error.response.status_code == 404:
            logging.debug("No identification found for %s", uri)
            stats.without_kvk += 1
            return None
        logging.warning("HTTP error for %s: %s", uri, error)
        stats.errors += 1
        return None
    except Exception as error:  # noqa: BLE001
        logging.warning("Request failed for %s: %s", uri, error)
        stats.errors += 1
        return None

    if not isinstance(ident_data, dict):
        logging.warning("Unexpected identificatie payload for %s", uri)
        stats.errors += 1
        return None

    stats.identification_success += 1
    kvk_nummer = ident_data.get("kvkNummer")
    if not isinstance(kvk_nummer, str) or not KVK_PATTERN.fullmatch(kvk_nummer):
        stats.without_kvk += 1
        return None

    stats.with_kvk += 1
    return to_output_record(ident_data, organisation.get("type"))


def write_json(path: Path, records: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(records, handle, ensure_ascii=False, indent=2)


def write_csv(path: Path, records: list[dict[str, Any]]) -> None:
    fieldnames = ["uri", "label", "kvkNummer", "organisatiecode", "type"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for record in records:
            writer.writerow({field: record.get(field) for field in fieldnames})


def print_summary(stats: Stats, record_count: int, output_dir: Path) -> None:
    logging.info("Finished processing organisations.")
    print("\n=== Rapport ===")
    print(f"Totaal organisaties: {stats.total_organisations}")
    print(f"Identificatie succesvol opgehaald: {stats.identification_success}")
    print(f"Met geldig KVK-nummer: {stats.with_kvk}")
    print(f"Zonder geldig KVK-nummer: {stats.without_kvk}")
    print(f"Fouten: {stats.errors}")
    print(f"Geschreven records: {record_count}")
    print(f"Output map: {output_dir.resolve()}")


async def run(args: argparse.Namespace) -> int:
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stats = Stats()
    semaphore = asyncio.Semaphore(max(args.concurrency, 1))

    async with httpx.AsyncClient(timeout=20.0) as client:
        organisations = await fetch_organisations(client)
        if args.limit is not None:
            organisations = organisations[: max(args.limit, 0)]
        stats.total_organisations = len(organisations)

        tasks = [
            fetch_identification(client, semaphore, organisation, stats)
            for organisation in organisations
        ]
        results = await asyncio.gather(*tasks)
        filtered = [record for record in results if record is not None]

        json_path = args.output_dir / "organisaties_met_kvk.json"
        csv_path = args.output_dir / "organisaties_met_kvk.csv"
        write_json(json_path, filtered)
        write_csv(csv_path, filtered)
        print_summary(stats, len(filtered), args.output_dir)

    return 0


def main() -> int:
    args = parse_args()
    setup_logging(args.log_level)
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
