"""End to end over the real sample files."""

import shutil

import pytest

from skypoints.cli import main
from skypoints.pipeline import render, run

from conftest import AS_OF, HEADER, SAMPLES


@pytest.fixture
def db(tmp_path):
    return str(tmp_path / "wh.duckdb")


def test_samples_end_to_end(db):
    report, wh = run([SAMPLES], AS_OF, db, batch_id="day1")

    assert len(report.files_read) == 5
    assert report.member_rows_read == 14  # 5 flat + 3 AUS + 3 USA + 3 IND
    assert report.members_staged == 13  # AUS-2 has enrollment month 13
    assert dict(report.rejects) == {"invalid_date": 1}
    assert report.country_counts == {
        "TABLE_USA": 4,
        "TABLE_INDIA": 4,
        "TABLE_AUSTRALIA": 3,
        "TABLE_PHILIPPINES": 1,
        "TABLE_CANADA": 1,
    }
    assert report.redemptions.applied == 2
    assert not report.failed

    [reject] = wh.fetch("SELECT record_key, rule_name, reason FROM audit.rejected_record")
    assert reject["record_key"] == "AUS-2" and "2021-13-13" in reject["reason"]
    wh.close()


def test_rerunning_a_batch_is_idempotent(db):
    first, wh = run([SAMPLES], AS_OF, db, batch_id="day1")
    wh.close()
    second, wh = run([SAMPLES], AS_OF, db, batch_id="day1")

    assert second.country_counts == first.country_counts
    assert wh.scalar("SELECT COUNT(*) FROM audit.rejected_record") == 1
    assert wh.scalar("SELECT COUNT(*) FROM core.redemption_current") == 2
    wh.close()


def test_member_moves_on_a_later_day(db, tmp_path):
    _, wh = run([SAMPLES], AS_OF, db, batch_id="day1")
    wh.close()
    day2 = tmp_path / "SKYPOINTS_MEMBER_20240116_09300000.dat"
    day2.write_text(HEADER + "\n|D|Ravi|223458|20101012|20240110|GLD|Sam|NY|USA|03051985|A\n")

    report, wh = run([day2], AS_OF, db, batch_id="day2")

    assert report.split.moved == 1
    assert wh.locate_member("223458") == ["TABLE_USA"]
    assert report.country_counts["TABLE_INDIA"] == 3
    assert report.country_counts["TABLE_USA"] == 5
    wh.close()


def test_a_bad_file_is_rejected_and_the_rest_still_loads(db, tmp_path):
    inbox = tmp_path / "inbox"
    shutil.copytree(SAMPLES, inbox)
    (inbox / "SKYPOINTS_MEMBER_20240115_23590000.dat").write_text("|D|no header|1\n")

    report, wh = run([inbox], AS_OF, db, batch_id="day1")

    assert [name for name, _ in report.files_rejected] == ["SKYPOINTS_MEMBER_20240115_23590000.dat"]
    assert report.members_staged == 13
    assert "file REJECTED" in render(report)
    wh.close()


def test_cli_runs_and_reports(db, capsys):
    code = main(["run", str(SAMPLES), "--as-of", "2024-01-15", "--db", db, "--batch-id", "d1"])

    out = capsys.readouterr().out
    assert code == 0
    assert "RESULT: OK" in out
    assert "possible_cross_country_duplicate" in out

    main(["query", "--db", db, "SELECT member_id FROM target.table_canada"])
    assert "22345" in capsys.readouterr().out


def test_cli_exit_code_signals_failed_invariants(db, monkeypatch):
    from skypoints import validation

    def always_fails(wh, batch_id):
        return validation.CheckResult("forced", "ERROR", "t", 1, 1)

    monkeypatch.setattr(validation, "CHECKS", [always_fails])

    assert main(["run", str(SAMPLES), "--as-of", "2024-01-15", "--db", db]) == 1
