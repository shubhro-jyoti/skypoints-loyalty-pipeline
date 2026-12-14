from dataclasses import replace
from datetime import date

import pytest

from skypoints.models import LandingRecord
from skypoints.sources import read_member_file
from skypoints.staging import stage_record
from skypoints.validation import run_checks
from skypoints.warehouse import Warehouse

from conftest import AS_OF, FLAT_SAMPLE, SAMPLES
from factories import member


@pytest.fixture
def wh():
    w = Warehouse(":memory:")
    yield w
    w.close()


def landing_for(m, **field_overrides):
    fields = {
        "member_name": m.member_name,
        "member_id": m.member_id,
        "enrollment_date": "x",
        "last_flight_date": None,
        "tier_code": m.tier_code,
        "agent_name": m.agent_name,
        "state": m.state,
        "country": m.country_code,
        "post_code": m.post_code,
        "dob": None,
        "is_active": m.is_active,
        "member_type": m.member_type,
    }
    fields.update(field_overrides)
    return LandingRecord(m.source_system, m.source_file, m.source_row_number, m.file_date, fields)


def load(wh, batch_id, members, landing=None, findings=()):
    wh.load_landing(landing if landing is not None else [landing_for(m) for m in members], batch_id)
    wh.load_staging(members, batch_id)
    wh.record_findings(list(findings), batch_id)
    wh.apply_country_split(batch_id)
    return {r.name: r for r in run_checks(wh, batch_id)}


def members(n, **kw):
    names = ["Elena", "Ravi", "Mateo", "Nora", "Jacob"]
    return [
        member(member_id=str(100 + i), member_name=names[i], source_row_number=2 + i, **kw)
        for i in range(n)
    ]


class TestCleanBatch:
    def test_every_check_passes(self, wh):
        results = load(wh, "b1", members(3))

        assert [r.name for r in results.values() if not r.passed] == []

    def test_results_are_persisted(self, wh):
        results = load(wh, "b1", members(3))

        rows = wh.fetch("SELECT check_name, passed FROM audit.dq_result WHERE batch_id = 'b1'")
        assert len(rows) == len(results)
        assert all(r["passed"] for r in rows)


class TestSampleDataIssues:
    """The checks exist because of what the sample files actually contain."""

    def run_samples(self, wh):
        recs = [
            r
            for f in (FLAT_SAMPLE, SAMPLES / "AUS.xlsx", SAMPLES / "USA.xlsx", SAMPLES / "IND.xlsx")
            for r in read_member_file(f).records
        ]
        staged, findings = [], []
        for r in recs:
            m, fs = stage_record(r, AS_OF)
            findings += fs
            if m:
                staged.append(m)
        wh.load_landing(recs, "s1")
        wh.load_staging(staged, "s1")
        wh.record_findings(findings, "s1")
        wh.apply_country_split("s1")
        return {r.name: r for r in run_checks(wh, "s1")}

    def test_mike_in_usa_and_aus_is_flagged_for_review(self, wh):
        result = self.run_samples(wh)["possible_cross_country_duplicate"]

        assert result.severity == "WARN"
        assert result.failed == 1
        assert "mike" in result.detail.lower()

    def test_short_member_ids_in_flat_file_are_flagged(self, wh):
        result = self.run_samples(wh)["member_id_length_outlier"]

        assert result.failed == 2
        assert "22345" in result.detail and "2256" in result.detail

    def test_name_is_not_a_usable_key(self, wh):
        assert self.run_samples(wh)["member_name_not_unique"].failed == 1  # Mike

    def test_no_hard_failures_on_sample_data(self, wh):
        results = self.run_samples(wh)

        assert [n for n, r in results.items() if r.severity == "ERROR" and not r.passed] == []


class TestInvariants:
    def test_member_in_two_country_tables_fails(self, wh):
        load(wh, "b1", members(1))
        wh.con.execute(
            "INSERT INTO target.table_india SELECT * REPLACE ('IND' AS country_code) "
            "FROM target.table_usa"
        )

        result = {r.name: r for r in run_checks(wh, "b1")}

        assert not result["member_in_exactly_one_country"].passed
        assert not result["core_matches_targets"].passed

    def test_row_in_wrong_country_table_fails(self, wh):
        load(wh, "b1", members(1))
        wh.con.execute("UPDATE target.table_usa SET country_code = 'IND'")

        result = {r.name: r for r in run_checks(wh, "b1")}

        assert not result["target_country_matches_table"].passed

    def test_column_silently_dropped_in_staging_fails(self, wh):
        # the staging table in the pdf lost agent_name on 4 of 5 rows
        ms = members(3)
        broken = [ms[0]] + [replace(m, agent_name=None) for m in ms[1:]]

        result = load(wh, "b1", broken, landing=[landing_for(m) for m in ms])

        check = result["column_dropped_in_staging"]
        assert check.severity == "ERROR" and check.failed == 2
        assert "agent_name" in check.detail

    def test_landing_rows_must_reconcile_to_staged_plus_rejected(self, wh):
        ms = members(3)

        result = load(wh, "b1", ms[:2], landing=[landing_for(m) for m in ms])

        assert not result["landing_reconciles"].passed
        assert result["landing_reconciles"].failed == 1

    def test_duplicate_member_in_one_file_is_warned(self, wh):
        dupes = [
            member(member_id="7", source_row_number=2),
            member(member_id="7", source_row_number=3, last_flight_date=date(2023, 12, 2)),
        ]

        result = load(wh, "b1", dupes)["duplicate_member_in_file"]

        assert result.severity == "WARN" and result.failed == 1


class TestRedemptionChecks:
    def test_orphan_redemptions_are_reported(self, wh):
        from skypoints.redemptions import flatten

        load(wh, "b1", members(1))
        rows, _ = flatten(
            {
                "member_id": "nobody",
                "feed_date": "20240115",
                "redemptions": [
                    {
                        "txn_id": "T1",
                        "txn_date": "20240110",
                        "partner": "AeroLink",
                        "miles_redeemed": 10,
                        "status": "COMPLETED",
                    }
                ],
            },
            "r.json",
            1,
        )
        wh.load_redemption_staging(rows, "b1")
        wh.apply_redemptions("b1")

        result = {r.name: r for r in run_checks(wh, "b1")}["orphan_redemption"]

        assert result.severity == "WARN" and result.failed == 1
