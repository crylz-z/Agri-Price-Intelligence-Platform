import csv
import io
import json as jsonlib
from datetime import date
from typing import Any

import pytest
import requests
from fsspec.implementations.local import LocalFileSystem

from src.etl import ingest, spot_checks
from src.etl.spot_checks import Cell

RICE = ingest.Table(ingest.RETAIL, "0042M4ARN01", "20261204T090535")
FISH = ingest.Table(ingest.FARMGATE, "0152M4GFPF0", "20261106T131946")
# Metadata as OpenSTAT shapes it: value codes differ per table, labels are indented.
METADATA = {
    RICE.id: [
        {
            "code": "Geolocation",
            "values": ["000000000", "130000000"],
            "valueTexts": ["Philippines", "..NCR - National Capital Region"],
        },
        {
            "code": "Commodity",
            "values": ["0", "1"],
            "valueTexts": ["RICE, WELL-MILLED, 1 KG", "RICE, REGULAR-MILLED, 1 KG"],
        },
        {"code": "Year", "values": ["7", "8"], "valueTexts": ["2025", "2026"]},
        {
            "code": "Period",
            "values": ["8", "9"],
            "valueTexts": ["September", "October"],
        },
    ],
    FISH.id: [
        {"code": "Geolocation", "values": ["608"], "valueTexts": ["PHILIPPINES"]},
        {
            "code": "Species",
            "values": ["00", "40"],
            "valueTexts": ["ALL SPECIES", "..Milkfish"],
        },
        {"code": "Year", "values": ["24"], "valueTexts": ["2026"]},
        {"code": "Quarter", "values": ["2"], "valueTexts": ["Quarter 3"]},
    ],
}
# Values keyed by each variable's code, in metadata order.
VALUES = {
    RICE.id: {
        ("000000000", "1", "8", "8"): "50.10",
        ("000000000", "1", "7", "8"): "40.23",
        ("130000000", "1", "8", "8"): "..",
    },
    FISH.id: {("608", "40", "24", "2"): "142.37"},
}


class FakeResponse:  # OpenSTAT starts its JSON with a UTF-8 byte order mark
    def __init__(self, body: bytes) -> None:
        self.content = body

    def raise_for_status(self) -> None:
        pass


class FakeSession:
    def __init__(self) -> None:
        self.queries: dict[str, Any] = {}

    def get(self, url: str, **_: Any) -> FakeResponse:
        table_id = url.rpartition("/")[2].removesuffix(".px")
        body = {"title": table_id, "variables": METADATA[table_id]}
        return FakeResponse(b"\xef\xbb\xbf" + jsonlib.dumps(body).encode())

    def post(self, url: str, json: Any, **_: Any) -> FakeResponse:
        table_id = url.rpartition("/")[2].removesuffix(".px")
        self.queries[table_id] = json
        columns = [{"code": v["code"], "type": "d"} for v in METADATA[table_id]]
        columns.append({"code": "Price", "type": "c"})
        data = [{"key": list(k), "values": [v]} for k, v in VALUES[table_id].items()]
        answer = {"columns": columns, "data": data}
        return FakeResponse(b"\xef\xbb\xbf" + jsonlib.dumps(answer).encode())


CELLS = {
    RICE.id: [
        Cell("PHILIPPINES", "RICE, REGULAR-MILLED, 1 KG", date(2026, 9, 1)),
        Cell("Philippines", "RICE, REGULAR-MILLED, 1 KG", date(2025, 9, 1)),
        Cell(
            "NCR - National Capital Region",
            "RICE, REGULAR-MILLED, 1 KG",
            date(2026, 9, 1),
        ),
    ],
    FISH.id: [Cell("PHILIPPINES", "Milkfish", date(2026, 7, 1))],
}


@pytest.fixture
def lake(tmp_path):
    return LocalFileSystem(auto_mkdir=True), tmp_path.as_posix()


def rows(body: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(body.decode("utf-8"))))


def test_fetch_matches_labels_in_any_case_and_keeps_missing_cells_empty():
    session = FakeSession()
    body = spot_checks.fetch(session, RICE, CELLS[RICE.id])  # type: ignore[arg-type]

    assert [r["value"] for r in rows(body)] == ["50.10", "40.23", ""]
    query = {
        q["code"]: q["selection"]["values"] for q in session.queries[RICE.id]["query"]
    }
    assert query == {
        "Geolocation": ["000000000", "130000000"],
        "Commodity": ["1"],
        "Year": ["7", "8"],
        "Period": ["8"],
    }
    assert session.queries[RICE.id]["response"] == {"format": "json"}


def test_fetch_finds_a_fish_quarter_by_its_first_month():
    body = spot_checks.fetch(FakeSession(), FISH, CELLS[FISH.id])  # type: ignore[arg-type]
    assert rows(body) == [
        {
            "geolocation": "PHILIPPINES",
            "commodity": "Milkfish",
            "month": "2026-07-01",
            "value": "142.37",
        }
    ]


def test_run_writes_one_file_per_release_and_skips_unchecked_tables(lake):
    fs, root = lake
    other = ingest.Table(ingest.RETAIL, "0042M4ARN04", "20261204T090600")
    tables = [RICE, other, FISH]

    written = spot_checks.run(FakeSession(), fs, root, tables, CELLS, delay=0)  # type: ignore[arg-type]
    assert written == [
        f"{root}/spot/table=0042M4ARN01/updated=20261204T090535.csv",
        f"{root}/spot/table=0152M4GFPF0/updated=20261106T131946.csv",
    ]
    session = FakeSession()
    assert spot_checks.run(session, fs, root, tables, CELLS, delay=0) == []  # type: ignore[arg-type]
    assert session.queries == {}


def test_a_cell_psa_no_longer_labels_is_logged_not_fatal(lake):
    fs, root = lake
    cells = {
        RICE.id: [Cell("Atlantis", "RICE, REGULAR-MILLED, 1 KG", date(2026, 9, 1))]
    }

    assert spot_checks.run(FakeSession(), fs, root, [RICE], cells, delay=0) == []  # type: ignore[arg-type]
    assert not fs.exists(f"{root}/spot")


def test_a_network_error_is_logged_not_fatal(lake):
    class Down(FakeSession):
        def get(self, url: str, **_: Any) -> FakeResponse:
            raise requests.ConnectionError(url)

    fs, root = lake
    assert spot_checks.run(Down(), fs, root, [RICE], CELLS, delay=0) == []  # type: ignore[arg-type]


def test_seed_names_only_tables_ingest_downloads():
    cells = spot_checks.load_cells()
    chosen = {t for tables in ingest.CHOSEN_TABLES.values() for t in tables}
    retail = {t for t in cells if t.startswith("0042M4ARN")}
    assert set(cells) - retail <= chosen
    assert sum(len(c) for c in cells.values()) == 30
