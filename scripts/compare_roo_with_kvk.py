from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from retryhttp import retry

ROO_BASE_URL = "https://api-organisaties.overheid.nl"
KVK_BASE_URL = "https://api.kvk.nl/api/v1"
KVK_PATTERN = re.compile(r"^\d{8}$")
PUNCTUATION_PATTERN = re.compile(r"[^\w\s]")
WHITESPACE_PATTERN = re.compile(r"\s+")
POSTCODE_SPACE_PATTERN = re.compile(r"\b(\d{4})\s+([a-z]{2})\b")
NL_POSTCODE_PATTERN = re.compile(r"^\d{4}\s?[a-zA-Z]{2}$")


@dataclass(slots=True)
class Stats:
    total_organisations: int = 0
    identification_success: int = 0
    with_kvk: int = 0
    without_kvk: int = 0
    errors: int = 0
    kvk_fetch_success: int = 0
    kvk_not_found: int = 0
    kvk_errors: int = 0
    compared_records: int = 0
    full_matches: int = 0
    name_mismatches: int = 0
    address_mismatches: int = 0
    missing_data: int = 0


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
async def get_json_with_retry(
    client: httpx.AsyncClient, url: str, *, headers: dict[str, str] | None = None
) -> Any:
    response = await client.get(url, headers=headers)
    response.raise_for_status()
    return response.json()


async def fetch_organisations(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    url = f"{ROO_BASE_URL}/v1/overheidsorganisaties"
    payload = await get_json_with_retry(client, url)
    if not isinstance(payload, list):
        raise ValueError("Unexpected payload for /v1/overheidsorganisaties")
    return payload


def identification_url(organisatie_uri: str) -> str:
    encoded_uri = quote(organisatie_uri, safe="")
    return f"{ROO_BASE_URL}/v1/overheidsorganisaties/{encoded_uri}/identificatie"


def roo_addresses_url(organisatie_uri: str) -> str:
    encoded_uri = quote(organisatie_uri, safe="")
    return f"{ROO_BASE_URL}/v1/overheidsorganisaties/{encoded_uri}/adressen"


def kvk_basisprofiel_url(kvk_nummer: str) -> str:
    return f"{KVK_BASE_URL}/basisprofielen/{kvk_nummer}"


def to_base_record(
    ident_data: dict[str, Any],
    organisation: dict[str, Any],
) -> dict[str, Any]:
    return {
        "organisatieUri": organisation.get("uri"),
        "type": organisation.get("type"),
        "uri": ident_data.get("uri"),
        "rooLabel": ident_data.get("label"),
        "kvkNummer": ident_data.get("kvkNummer"),
        "organisatiecode": ident_data.get("organisatiecode"),
        "btwNummer": ident_data.get("btwNummer"),
        "oin": ident_data.get("oin"),
        "systeemId": ident_data.get("systeemId"),
    }


def normalize_text(value: str | None, *, remove_spaces: bool = False) -> str:
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKC", value).lower().strip()
    # Normalize known city name variants before punctuation stripping.
    normalized = (
        normalized
        .replace("'s-gravenhage", "den haag")
        .replace("’s-gravenhage", "den haag")
        .replace("'s-hertogenbosch", "den bosch")
        .replace("’s-hertogenbosch", "den bosch")
    )
    normalized = PUNCTUATION_PATTERN.sub(" ", normalized)
    normalized = normalized.replace("s gravenhage", "den haag")
    normalized = normalized.replace("s hertogenbosch", "den bosch")
    normalized = WHITESPACE_PATTERN.sub(" ", normalized).strip()
    if remove_spaces:
        return normalized.replace(" ", "")
    return normalized


def compose_address(adres: dict[str, Any]) -> str:
    postbus_part = None
    postbus = adres.get("postbus")
    if postbus:
        postbus_part = f"postbus {postbus}"

    land = adres.get("land")
    if isinstance(land, str):
        land = land.strip() or None
    else:
        land = None

    if land is None:
        postcode = adres.get("postcode")
        provincie = adres.get("provincie")
        # If we can infer a Dutch address shape, default to Nederland.
        if (
            isinstance(postcode, str)
            and NL_POSTCODE_PATTERN.fullmatch(postcode.strip())
        ) or provincie:
            land = "Nederland"

    full_address = adres.get("volledigAdres")
    if isinstance(full_address, str) and full_address.strip():
        if land:
            return f"{full_address.strip()} {land}".strip()
        return full_address.strip()

    parts = [
        postbus_part,
        adres.get("openbareRuimte"),
        adres.get("straatnaam"),
        adres.get("straatHuisnummer"),
        adres.get("huisnummer"),
        adres.get("huisletter"),
        adres.get("huisnummerToevoeging"),
        adres.get("toevoeging"),
        adres.get("toevoegingAdres"),
        adres.get("postcode"),
        adres.get("woonplaats"),
        adres.get("plaats"),
        land,
    ]
    joined = " ".join(str(part).strip() for part in parts if part)
    return joined.strip()


def normalize_address_list(addresses: list[dict[str, Any]]) -> list[str]:
    normalized_addresses: list[str] = []
    for address in addresses:
        if not isinstance(address, dict):
            continue
        rendered = compose_address(address)
        normalized = normalize_text(rendered)
        # Normalize Dutch postcode spacing only: "1234 ab" -> "1234ab".
        normalized = POSTCODE_SPACE_PATTERN.sub(r"\1\2", normalized)
        if normalized:
            normalized_addresses.append(normalized)
    return normalized_addresses


def filter_addresses_by_type(
    addresses: list[dict[str, Any]],
    *,
    type_key: str,
    contains_text: str,
) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    needle = contains_text.lower()
    for address in addresses:
        address_type = address.get(type_key)
        if isinstance(address_type, str) and needle in address_type.lower():
            filtered.append(address)
    return filtered


def compare_address_sets(
    roo_norm: list[str],
    kvk_norm: list[str],
) -> bool | None:
    if not roo_norm or not kvk_norm:
        return None
    return any(roo_addr == kvk_addr for roo_addr in roo_norm for kvk_addr in kvk_norm)


def extract_kvk_name(kvk_payload: dict[str, Any]) -> str | None:
    for key in ("naam", "statutaireNaam"):
        value = kvk_payload.get(key)
        if isinstance(value, str) and value.strip():
            return value

    handelsnamen = kvk_payload.get("handelsnamen")
    if isinstance(handelsnamen, list):
        for item in handelsnamen:
            if isinstance(item, dict):
                naam = item.get("naam")
                if isinstance(naam, str) and naam.strip():
                    return naam
    return None


def extract_kvk_addresses(kvk_payload: dict[str, Any]) -> list[dict[str, Any]]:
    addresses: list[dict[str, Any]] = []
    embedded = kvk_payload.get("_embedded")
    if not isinstance(embedded, dict):
        return addresses

    hoofdvestiging = embedded.get("hoofdvestiging")
    if isinstance(hoofdvestiging, dict):
        hoofdvestiging_addresses = hoofdvestiging.get("adressen")
        if isinstance(hoofdvestiging_addresses, list):
            addresses.extend(
                item for item in hoofdvestiging_addresses if isinstance(item, dict)
            )
    return addresses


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
    return to_base_record(ident_data, organisation)


async def fetch_roo_addresses(
    client: httpx.AsyncClient,
    organisation_uri: str,
) -> list[dict[str, Any]]:
    try:
        payload = await get_json_with_retry(client, roo_addresses_url(organisation_uri))
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 404:
            return []
        raise

    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


def determine_comparison_status(
    *,
    name_match: bool,
    address_match: bool | None,
    roo_name_norm: str,
    kvk_name_norm: str,
) -> str:
    if not roo_name_norm or not kvk_name_norm:
        return "missing_data"
    if not name_match:
        return "name_mismatch"
    if address_match is False:
        return "address_mismatch"
    if address_match is None:
        return "missing_data"
    return "match"


async def enrich_and_compare(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    record: dict[str, Any],
    kvk_headers: dict[str, str],
    stats: Stats,
) -> dict[str, Any]:
    kvk_nummer = record.get("kvkNummer")
    organisatie_uri = record.get("organisatieUri")
    if not isinstance(kvk_nummer, str) or not isinstance(organisatie_uri, str):
        stats.kvk_errors += 1
        stats.errors += 1
        record.update(
            {
                "comparisonStatus": "missing_data",
                "nameMatch": False,
                "addressMatch": "unknown",
            }
        )
        return record

    try:
        async with semaphore:
            kvk_payload = await get_json_with_retry(
                client, kvk_basisprofiel_url(kvk_nummer), headers=kvk_headers
            )
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 404:
            stats.kvk_not_found += 1
            record.update(
                {
                    "comparisonStatus": "kvk_not_found",
                    "nameMatch": False,
                    "addressMatch": "unknown",
                    "kvkNaam": None,
                    "kvkNaamNorm": "",
                    "kvkAdresNorm": [],
                    "kvkAdressenRaw": [],
                    "rooNaamNorm": normalize_text(record.get("rooLabel")),
                    "rooAdresNorm": [],
                    "rooAdressenRaw": [],
                }
            )
            return record
        stats.kvk_errors += 1
        stats.errors += 1
        record.update(
            {
                "comparisonStatus": "kvk_error",
                "nameMatch": False,
                "addressMatch": "unknown",
            }
        )
        return record
    except Exception as error:  # noqa: BLE001
        logging.warning("KVK request failed for %s: %s", kvk_nummer, error)
        stats.kvk_errors += 1
        stats.errors += 1
        record.update(
            {
                "comparisonStatus": "kvk_error",
                "nameMatch": False,
                "addressMatch": "unknown",
            }
        )
        return record

    if not isinstance(kvk_payload, dict):
        stats.kvk_errors += 1
        stats.errors += 1
        record.update(
            {
                "comparisonStatus": "kvk_error",
                "nameMatch": False,
                "addressMatch": "unknown",
            }
        )
        return record

    stats.kvk_fetch_success += 1
    stats.compared_records += 1

    roo_addresses = await fetch_roo_addresses(client, organisatie_uri)
    kvk_addresses = extract_kvk_addresses(kvk_payload)
    kvk_name = extract_kvk_name(kvk_payload)
    roo_name = record.get("rooLabel")
    roo_name_norm = normalize_text(roo_name if isinstance(roo_name, str) else None)
    kvk_name_norm = normalize_text(kvk_name)
    name_match = bool(roo_name_norm and kvk_name_norm and roo_name_norm == kvk_name_norm)

    roo_bezoek_raw = filter_addresses_by_type(
        roo_addresses, type_key="adresType", contains_text="bezoek"
    )
    roo_post_raw = filter_addresses_by_type(
        roo_addresses, type_key="adresType", contains_text="post"
    )
    kvk_bezoek_raw = filter_addresses_by_type(
        kvk_addresses, type_key="type", contains_text="bezoek"
    )
    kvk_correspondentie_raw = filter_addresses_by_type(
        kvk_addresses, type_key="type", contains_text="correspondentie"
    )

    roo_bezoek_norm = normalize_address_list(roo_bezoek_raw)
    roo_post_norm = normalize_address_list(roo_post_raw)
    kvk_bezoek_norm = normalize_address_list(kvk_bezoek_raw)
    kvk_correspondentie_norm = normalize_address_list(kvk_correspondentie_raw)

    bezoek_match = compare_address_sets(roo_bezoek_norm, kvk_bezoek_norm)
    post_match = compare_address_sets(roo_post_norm, kvk_correspondentie_norm)

    address_match: bool | None
    if bezoek_match is False or post_match is False:
        address_match = False
    elif bezoek_match is None or post_match is None:
        address_match = None
    else:
        address_match = bezoek_match and post_match

    comparison_status = determine_comparison_status(
        name_match=name_match,
        address_match=address_match,
        roo_name_norm=roo_name_norm,
        kvk_name_norm=kvk_name_norm,
    )

    if comparison_status == "match":
        stats.full_matches += 1
    elif comparison_status == "name_mismatch":
        stats.name_mismatches += 1
    elif comparison_status == "address_mismatch":
        stats.address_mismatches += 1
    elif comparison_status == "missing_data":
        stats.missing_data += 1

    record.update(
        {
            "kvkNaam": kvk_name,
            "kvkNaamNorm": kvk_name_norm,
            "rooNaamNorm": roo_name_norm,
            "rooAdresNorm": normalize_address_list(roo_addresses),
            "kvkAdresNorm": normalize_address_list(kvk_addresses),
            "rooAdressenRaw": roo_addresses,
            "kvkAdressenRaw": kvk_addresses,
            "rooBezoekAdressenRaw": roo_bezoek_raw,
            "rooPostAdressenRaw": roo_post_raw,
            "kvkBezoekAdressenRaw": kvk_bezoek_raw,
            "kvkCorrespondentieAdressenRaw": kvk_correspondentie_raw,
            "rooBezoekAdresNorm": roo_bezoek_norm,
            "rooPostAdresNorm": roo_post_norm,
            "kvkBezoekAdresNorm": kvk_bezoek_norm,
            "kvkCorrespondentieAdresNorm": kvk_correspondentie_norm,
            "bezoekAdresMatch": "unknown" if bezoek_match is None else bezoek_match,
            "postAdresMatch": "unknown" if post_match is None else post_match,
            "nameMatch": name_match,
            "addressMatch": (
                "unknown"
                if address_match is None
                else address_match
            ),
            "comparisonStatus": comparison_status,
        }
    )
    return record


def write_json(path: Path, records: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(records, handle, ensure_ascii=False, indent=2)


def write_csv(path: Path, records: list[dict[str, Any]]) -> None:
    fieldnames = [
        "organisatieUri",
        "kvkNummer",
        "rooLabel",
        "kvkNaam",
        "nameMatch",
        "addressMatch",
        "comparisonStatus",
        "organisatiecode",
        "type",
    ]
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
    print(f"KVK basisprofielen opgehaald: {stats.kvk_fetch_success}")
    print(f"KVK niet gevonden (404): {stats.kvk_not_found}")
    print(f"KVK fouten: {stats.kvk_errors}")
    print(f"Vergelijkbare records: {stats.compared_records}")
    print(f"Volledige matches: {stats.full_matches}")
    print(f"Naam mismatches: {stats.name_mismatches}")
    print(f"Adres mismatches: {stats.address_mismatches}")
    print(f"Missing data: {stats.missing_data}")
    print(f"Fouten: {stats.errors}")
    print(f"Geschreven records: {record_count}")
    print(f"Output map: {output_dir.resolve()}")


async def run(args: argparse.Namespace) -> int:
    kvk_api_key = os.getenv("KVK_API_KEY")
    if not kvk_api_key:
        raise RuntimeError(
            "KVK_API_KEY ontbreekt. Zet deze environment variable voordat je het script draait."
        )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stats = Stats()
    semaphore = asyncio.Semaphore(max(args.concurrency, 1))
    kvk_headers = {"apikey": kvk_api_key}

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

        comparison_tasks = [
            enrich_and_compare(client, semaphore, record, kvk_headers, stats)
            for record in filtered
        ]
        compared_records = await asyncio.gather(*comparison_tasks)

        json_path = args.output_dir / "organisaties_met_kvk.json"
        csv_path = args.output_dir / "organisaties_met_kvk.csv"
        write_json(json_path, compared_records)
        write_csv(csv_path, compared_records)
        print_summary(stats, len(compared_records), args.output_dir)

    return 0


def main() -> int:
    args = parse_args()
    setup_logging(args.log_level)
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
