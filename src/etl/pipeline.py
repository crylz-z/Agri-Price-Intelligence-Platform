"""PSA OpenSTAT -> raw snapshots on R2 -> dbt build of the mart.

    uv run python -m src.etl.pipeline           # dbt runs if ingest wrote or a mart is stale
    uv run python -m src.etl.pipeline --build   # always run dbt (e.g. after a fix)

dbt runs as write-audit-publish: a failed test leaves every mart on R2 as it was and
the run exits 1. The next run finds the marts older than the newest snapshot and
builds again.
"""

import os
import sys
import tempfile
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from dbt.cli.main import dbtRunner
from dotenv import load_dotenv
from fsspec import AbstractFileSystem

from src.core import storage
from src.core.logger import get_logger
from src.etl import ingest, spot_checks

logger = get_logger(__name__)

DBT_DIR = str(Path(__file__).parents[2] / "dbt")
DB_PATH_ENV = "APIP_DUCKDB_PATH"  # read by dbt/profiles.yml
MARTS_PATH = "path:models/marts"
# The models in dbt/models/marts/; a pytest checks the two match.
MARTS = (
    "change_only_monthly",
    "farmer_share_monthly",
    "food_verdicts",
    "growth_since_2018",
    "price_changes_yearly",
    "seasonal_baseline",
)


def build(extra: Sequence[str] = ()) -> bool:
    """Build and test everything but the marts, then write the marts only if all passed.

    dbt skips a model after a failed test only when the model descends from every
    node the test refs, so a test that also refs a seed the marts don't use (the
    spot checks) never held a mart back. The audit tables live in a scratch DuckDB
    file so the publish invocation can read them.
    """
    args = ["--project-dir", DBT_DIR, "--profiles-dir", DBT_DIR, *extra]
    runner = dbtRunner()
    with tempfile.TemporaryDirectory() as scratch:
        os.environ[DB_PATH_ENV] = str(Path(scratch) / "audit.duckdb")
        try:
            if not runner.invoke(["build", *args, "--exclude", MARTS_PATH]).success:
                logger.error("A dbt test failed; no mart was written.")
                return False
            return bool(runner.invoke(["build", *args, "--select", MARTS_PATH]).success)
        finally:
            del os.environ[DB_PATH_ENV]


def stale(fs: AbstractFileSystem, root: str, newest_snapshot: datetime | None) -> bool:
    """True when a mart is missing or older than the newest snapshot: one HEAD per mart."""
    if newest_snapshot is None:
        return False
    built = [storage.modified(fs, f"{root}/mart/{m}.parquet") for m in MARTS]
    return any(t is None or t < newest_snapshot for t in built)


def run(written: list[str], force: bool = False, is_stale: bool = False) -> bool:
    """Build the mart if ingest wrote a snapshot, a mart is stale, or forced.

    False on failure.
    """
    if not (written or force or is_stale):
        logger.info("No new release; dbt skipped.")
        return True
    if is_stale and not (written or force):
        logger.info("A mart is older than the newest snapshot; retrying dbt.")
    return build()


def main() -> None:
    load_dotenv()
    fs, root = storage.filesystem(), storage.root()
    force = "--build" in sys.argv[1:]
    with ingest.make_session() as session:
        result = ingest.run(session, fs, root)
        spots = spot_checks.run(session, fs, root, result.tables)
    logger.info(
        "Ingest finished.",
        snapshots_written=len(result.written),
        spot_checks_written=len(spots),
    )
    is_stale = not (result.written or force) and stale(fs, root, result.newest_kept)
    if not run(result.written, force=force, is_stale=is_stale):
        logger.error("dbt build failed.")
        sys.exit(1)


if __name__ == "__main__":
    main()
