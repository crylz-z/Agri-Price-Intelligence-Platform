"""Read a few cells of each PSA release from OpenSTAT's JSON API, beside its CSV.

`dbt/seeds/spot_checks.csv` names the cells: table, geolocation and commodity as
PSA labels them (without the indent dots; any case), and month. For each table whose current
release has no `spot/table=<id>/updated=<YYYYMMDDTHHMMSS>.csv` yet, one GET reads
the table's metadata and one POST asks for those cells in `"format": "json"`.
OpenSTAT serves the JSON from a separate path than the CSV, so `assert_spot_checks`
catches a CSV parsing bug, and both sides come from the same release, so a PSA
revision can't fail it (ADR 29). Like snapshots, spot files are written once.

A table that fails here is logged and skipped, never fatal: its snapshot is already
stored, the next run retries the missing file, and the dbt test fails until then.
"""

import csv
import io
import json
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import requests
from fsspec import AbstractFileSystem

from src.core import storage
from src.core.logger import get_logger
from src.etl.ingest import BASE_URL, REQUEST_DELAY_SECONDS, TIMEOUT_SECONDS, Table

logger = get_logger(__name__)

SEED = Path(__file__).parents[2] / "dbt" / "seeds" / "spot_checks.csv"
HEADER = ["geolocation", "commodity", "month", "value"]


@dataclass(frozen=True)
class Cell:
    geolocation: str
    commodity: str
    month: date


def load_cells(seed: Path = SEED) -> dict[str, list[Cell]]:
    cells: dict[str, list[Cell]] = defaultdict(list)
    with seed.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            cells[row["table_id"]].append(
                Cell(
                    row["geolocation"],
                    row["commodity"],
                    date.fromisoformat(row["month"]),
                )
            )
    return dict(cells)


def spot_path(root: str, table: Table) -> str:
    return f"{root}/spot/table={table.id}/updated={table.updated}.csv"


def _json(response: requests.Response) -> Any:
    # OpenSTAT prefixes its JSON with a UTF-8 byte order mark.
    response.raise_for_status()
    return json.loads(response.content.decode("utf-8-sig"))


def _labels(cell: Cell, code: str) -> set[str]:
    """PSA's labels for this cell in the variable `code`."""
    if code == "Geolocation":
        return {cell.geolocation}
    if code == "Year":
        return {str(cell.month.year)}
    if code in ("Period", "Month"):  # "September"; "Sep" in CPI; AFN11 says "Month"
        return {cell.month.strftime("%B"), cell.month.strftime("%b")}
    if code == "Quarter":  # fish; the cell's month is the quarter's first
        return {f"Quarter {(cell.month.month - 1) // 3 + 1}"}
    return {cell.commodity}  # "Commodity", "Type", "Species", ...


def _code(variable: dict[str, Any], labels: set[str], table_id: str) -> str:
    # Label case differs across tables ("Philippines" vs "PHILIPPINES").
    wanted = {label.lower() for label in labels}
    codes = [
        code
        for code, text in zip(variable["values"], variable["valueTexts"], strict=True)
        if text.lstrip(".").lower() in wanted
    ]
    if len(codes) != 1:
        raise ValueError(
            f"{table_id}: {len(codes)} {variable['code']} values match {labels}"
        )
    return str(codes[0])


def fetch(session: requests.Session, table: Table, cells: list[Cell]) -> bytes:
    """The cells' values as PSA's JSON API gives them, as CSV (missing values empty)."""
    url = f"{BASE_URL}/{table.folder}/{table.id}.px"
    variables = _json(session.get(url, timeout=TIMEOUT_SECONDS))["variables"]
    keys = [
        {v["code"]: _code(v, _labels(c, v["code"]), table.id) for v in variables}
        for c in cells
    ]
    query = {
        "query": [
            {
                "code": v["code"],
                "selection": {
                    "filter": "item",
                    "values": sorted({k[v["code"]] for k in keys}),
                },
            }
            for v in variables
        ],
        "response": {"format": "json"},
    }
    answer = _json(session.post(url, json=query, timeout=TIMEOUT_SECONDS))
    order = [c["code"] for c in answer["columns"] if c["type"] != "c"]
    values = {tuple(row["key"]): row["values"][0] for row in answer["data"]}

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADER)
    for cell, key in zip(cells, keys, strict=True):
        value = values.get(tuple(key[code] for code in order))
        if value is None:
            raise ValueError(f"{table.id}: OpenSTAT returned no value for {cell}")
        number = value if value.strip(".") else ""  # ".", ".." or "..." = missing
        writer.writerow(
            [cell.geolocation, cell.commodity, cell.month.isoformat(), number]
        )
    return out.getvalue().encode("utf-8")


def run(
    session: requests.Session,
    fs: AbstractFileSystem,
    root: str,
    tables: list[Table],
    cells: dict[str, list[Cell]] | None = None,
    delay: float = REQUEST_DELAY_SECONDS,
) -> list[str]:
    """Write the spot file of each checked table's current release; the paths written."""
    cells = load_cells() if cells is None else cells
    written = []
    for table in tables:
        if table.id not in cells:
            continue
        path = spot_path(root, table)
        if storage.modified(fs, path) is not None:
            continue
        time.sleep(delay)
        try:
            body = fetch(session, table, cells[table.id])
        except (requests.RequestException, ValueError, KeyError) as error:
            logger.warning("Spot check not fetched.", table=table.id, error=str(error))
            continue
        fs.pipe_file(path, body)
        logger.info("Wrote spot check.", path=path)
        written.append(path)
    return written
