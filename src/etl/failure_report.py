"""Write a failed pipeline run as a GitHub issue body, in one format for every failure.

    uv run python -m src.etl.failure_report <run_url>   # markdown on stdout

The workflow posts it as a new `pipeline-failure` issue, or as a comment on the one
already open, and closes that issue on the next run that passes. It reads
`dbt/target/run_results.json`, which exists on a fresh runner only if dbt ran.
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DBT_DIR = Path(__file__).parents[2] / "dbt"
PHT = timezone(timedelta(hours=8), "PHT")  # Asia/Manila has no daylight saving
FAILED = {"fail", "error", "runtime error"}
MAX_DETAIL = 200


def _name(unique_id: str) -> str:
    # "test.apip.assert_spot_checks" -> "assert_spot_checks"
    return unique_id.split(".")[2]


def _detail(result: dict[str, Any]) -> str:
    if result["status"] == "fail":
        n = result["failures"]
        return f"{n} row" if n == 1 else f"{n} rows"
    first = (result.get("message") or "").strip().splitlines()[:1]
    text = first[0] if first else ""
    return text[:MAX_DETAIL].replace("|", "\\|")


def _meaning(name: str, tests_dir: Path) -> str | None:
    """A singular test's header comment, which says what a failure means."""
    path = tests_dir / f"{name}.sql"
    if not path.exists():
        return None
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("--"):
            break
        lines.append(line.removeprefix("--").strip())
    return " ".join(lines) or None


def render(
    run_results: dict[str, Any] | None,
    run_url: str,
    now: datetime,
    trigger: str = "schedule",
    tests_dir: Path = DBT_DIR / "tests",
) -> str:
    failed = [
        r for r in (run_results or {}).get("results", []) if r["status"] in FAILED
    ]
    out = [
        f"## Run failed {now.astimezone(PHT):%Y-%m-%d %H:%M} PHT",
        f"[{run_url.rsplit('/', 1)[-1]}]({run_url}) · trigger: {trigger}",
        "",
        "### What failed",
    ]
    if failed:
        out += ["| Check | Result | Detail |", "|---|---|---|"]
        out += [
            f"| `{_name(r['unique_id'])}` | {r['status']} | {_detail(r)} |"
            for r in failed
        ]
    else:
        out.append(
            "The run stopped before dbt finished: ingest, setup or R2. "
            "Read the failed step in the run log."
        )
    meanings = [
        (n, _meaning(n, tests_dir)) for n in (_name(r["unique_id"]) for r in failed)
    ]
    if any(m for _, m in meanings):
        out += ["", "### What it means"]
        out += [f"- **`{n}`**: {m}" for n, m in meanings if m]
    out += [
        "",
        "### What to do",
        f"1. Open the run and download its `dbt-logs-{run_url.rsplit('/', 1)[-1]}` "
        "artifact for the full log.",
        "2. Fix the code or seed on a branch (`.claude/rules/pipeline.md` explains each "
        "check), and merge it.",
        "3. Run the workflow by hand with **build** ticked. A passing run closes this issue.",
        "",
        "Until a run passes, the dashboard shows the last data a passing run published.",
    ]
    return "\n".join(out) + "\n"


def main() -> None:
    results_path = DBT_DIR / "target" / "run_results.json"
    results = (
        json.loads(results_path.read_text("utf-8")) if results_path.exists() else None
    )
    trigger = os.environ.get("GITHUB_EVENT_NAME", "manual")
    sys.stdout.write(render(results, sys.argv[1], datetime.now(PHT), trigger))


if __name__ == "__main__":
    main()
