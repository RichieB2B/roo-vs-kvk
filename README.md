# ROO vs KVK vergelijking

Python-script dat via de ROO API actuele organisaties met een geldig KVK-nummer ophaalt, daarna het KVK Basisprofiel ophaalt en naam/adresgegevens vergelijkt.

Bron OpenAPI's:
- https://api-organisaties.overheid.nl/v1/openapi.json
- https://developers.kvk.nl/cms/api/uploads/api_basisprofiel.yaml

## Vereisten

- Python 3.11+
- `uv`
- KVK API key (`KVK_API_KEY`)

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install uv
uv sync
```

## Uitvoeren

Standaard run:

```bash
source .venv/bin/activate
export KVK_API_KEY="jouw_api_key"
python scripts/compare_roo_with_kvk.py
```

Snelle test-run:

```bash
source .venv/bin/activate
export KVK_API_KEY="jouw_api_key"
python scripts/compare_roo_with_kvk.py --limit 10 --concurrency 5
```

Beschikbare flags:

- `--limit`: maximaal aantal organisaties om te verwerken
- `--concurrency`: aantal parallelle requests naar identificatie-endpoint
- `--output-dir`: map voor outputbestanden (standaard `output`)
- `--log-level`: `DEBUG`, `INFO`, `WARNING`, `ERROR`

## Vergelijkregels

- Naamvergelijking: strict-normalized exact match (`rooNaamNorm == kvkNaamNorm`)
- Adresvergelijking: strict-normalized exact match op minimaal 1 ROO-adres vs 1 KVK-adres
- Normalisatie:
  - lowercase
  - trim
  - multiple whitespace samenvoegen
  - leestekens verwijderen

## Output

Na afloop schrijft het script:

- `output/organisaties_met_kvk.json`
- `output/organisaties_met_kvk.csv`

JSON bevat onder andere:

- ROO velden: `organisatieUri`, `rooLabel`, `rooNaamNorm`, `rooAdresNorm`
- KVK velden: `kvkNummer`, `kvkNaam`, `kvkNaamNorm`, `kvkAdresNorm`
- Ruwe adresdata: `rooAdressenRaw`, `kvkAdressenRaw`
- Vergelijkresultaat: `nameMatch`, `addressMatch`, `comparisonStatus`

Mogelijke `comparisonStatus` waarden:

- `match`
- `name_mismatch`
- `address_mismatch`
- `missing_data`
- `kvk_not_found`
- `kvk_error`

Het script toont daarnaast een rapport met aantallen voor o.a. KVK-ophaalresultaten en vergelijkuitkomsten.

## Handige jq-queries

Alle records met `comparisonStatus` ongelijk aan `match`:

```bash
jq '.[] | select(.comparisonStatus != "match")' output/organisaties_met_kvk.json
```

Aantal records met `comparisonStatus` ongelijk aan `match`:

```bash
jq '[.[] | select(.comparisonStatus != "match")] | length' output/organisaties_met_kvk.json
```

Alleen records met `name_mismatch`:

```bash
jq '.[] | select(.comparisonStatus == "name_mismatch")' output/organisaties_met_kvk.json
```

Alleen records met `address_mismatch`:

```bash
jq '.[] | select(.comparisonStatus == "address_mismatch")' output/organisaties_met_kvk.json
```

Compact overzicht: aantal records per `comparisonStatus`:

```bash
jq 'group_by(.comparisonStatus) | map({comparisonStatus: .[0].comparisonStatus, count: length})' output/organisaties_met_kvk.json
```

## Alleen verschillen tonen (Python script)

Toon alleen records met echte verschillen in naam, bezoekadres of postadres:

```bash
python scripts/show_differences.py
```

Optioneel met custom inputbestand:

```bash
python scripts/show_differences.py --input output/organisaties_met_kvk.json
```
