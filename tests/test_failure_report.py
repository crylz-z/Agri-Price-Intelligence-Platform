from datetime import datetime, timezone

from src.etl.failure_report import render

URL = "https://github.com/o/r/actions/runs/123"
NOW = datetime(2026, 12, 10, 17, 40, tzinfo=timezone.utc)


def _results(*rows):
    return {"results": [dict(r) for r in rows]}


def test_failed_test_shows_rows_and_meaning(tmp_path):
    (tmp_path / "assert_x.sql").write_text(
        "-- A seed price no longer matches PSA.\n-- Refresh the seed.\nselect 1\n",
        encoding="utf-8",
    )
    body = render(
        _results(
            {"unique_id": "test.apip.assert_x", "status": "fail", "failures": 3},
            {"unique_id": "test.apip.assert_ok", "status": "pass", "failures": 0},
        ),
        URL,
        NOW,
        tests_dir=tmp_path,
    )
    assert "| `assert_x` | fail | 3 rows |" in body
    assert "assert_ok" not in body
    assert (
        "- **`assert_x`**: A seed price no longer matches PSA. Refresh the seed."
        in body
    )
    assert "dbt-logs-123" in body


def test_error_message_is_first_line_trimmed_and_escaped(tmp_path):
    message = "Binder Error: a | b " + "x" * 300 + "\nsecond line"
    body = render(
        _results(
            {"unique_id": "model.apip.stg_y", "status": "error", "message": message}
        ),
        URL,
        NOW,
        tests_dir=tmp_path,
    )
    row = next(line for line in body.splitlines() if line.startswith("| `stg_y`"))
    assert "a \\| b" in row
    assert "second line" not in body
    assert "x" * 200 not in row
    assert "### What it means" not in body


def test_no_run_results_means_stopped_before_dbt(tmp_path):
    body = render(None, URL, NOW, trigger="workflow_dispatch", tests_dir=tmp_path)
    assert "stopped before dbt finished" in body
    assert "trigger: workflow_dispatch" in body
    assert "| Check |" not in body


def test_one_failing_row_is_singular(tmp_path):
    body = render(
        _results({"unique_id": "test.apip.assert_z", "status": "fail", "failures": 1}),
        URL,
        NOW,
        tests_dir=tmp_path,
    )
    assert "| `assert_z` | fail | 1 row |" in body


def test_header_time_is_pht(tmp_path):
    body = render(None, URL, NOW, tests_dir=tmp_path)
    assert body.startswith("## Run failed 2026-12-11 01:40 PHT\n")
