# ROO organisaties met KVK

Python-script om via de ROO API alle actuele organisaties te vinden met een geldig KVK-nummer.

Bron OpenAPI:
- https://api-organisaties.overheid.nl/v1/openapi.json

## Vereisten

- Python 3.11+
- `uv`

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
python scripts/fetch_orgs_with_kvk.py
```

Snelle test-run:

```bash
source .venv/bin/activate
python scripts/fetch_orgs_with_kvk.py --limit 10 --concurrency 5
```

Beschikbare flags:

- `--limit`: maximaal aantal organisaties om te verwerken
- `--concurrency`: aantal parallelle requests naar identificatie-endpoint
- `--output-dir`: map voor outputbestanden (standaard `output`)
- `--log-level`: `DEBUG`, `INFO`, `WARNING`, `ERROR`

## Output

Na afloop schrijft het script:

- `output/organisaties_met_kvk.json`
- `output/organisaties_met_kvk.csv`

Het script toont daarnaast een kort rapport met aantallen (totaal, met/zonder KVK, fouten).
