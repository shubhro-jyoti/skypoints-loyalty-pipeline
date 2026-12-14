from datetime import date

import pytest

from skypoints.sources import read_member_file
from skypoints.staging import stage_record
from skypoints.warehouse import Warehouse

from conftest import AS_OF, FLAT_SAMPLE
from factories import member


@pytest.fixture
def wh():
    w = Warehouse(":memory:")
    yield w
    w.close()


def run_batch(wh, batch_id, members):
    wh.load_staging(members, batch_id)
    return wh.apply_country_split(batch_id)


def where_is(wh, member_id):
    """Every (table, country) a member currently appears in."""
    return wh.locate_member(member_id)


class TestRouting:
    def test_spec_sample_lands_one_member_per_country_table(self, wh):
        staged = [stage_record(r, AS_OF)[0] for r in read_member_file(FLAT_SAMPLE).records]

        run_batch(wh, "b1", staged)

        assert wh.country_counts() == {
            "TABLE_USA": 1,
            "TABLE_INDIA": 1,
            "TABLE_PHILIPPINES": 1,
            "TABLE_CANADA": 1,
            "TABLE_AUSTRALIA": 1,
        }
        assert where_is(wh, "223459") == ["TABLE_PHILIPPINES"]  # 'PHIL' in the source
        assert where_is(wh, "2256") == ["TABLE_AUSTRALIA"]  # 'AU' in the source

    def test_target_row_keeps_derived_columns(self, wh):
        run_batch(wh, "b1", [member(member_id="7", country_code="IND")])

        [row] = wh.fetch("SELECT * FROM target.table_india")
        assert row["age"] == 38
        assert row["is_stale_member"] is False
        assert row["batch_id"] == "b1"


class TestLatestRecordWins:
    def test_within_one_batch_the_latest_flight_wins(self, wh):
        stats = run_batch(
            wh,
            "b1",
            [
                member(member_id="42", country_code="USA", last_flight_date=date(2023, 1, 1)),
                member(member_id="42", country_code="IND", last_flight_date=date(2023, 6, 1)),
            ],
        )

        assert where_is(wh, "42") == ["TABLE_INDIA"]
        assert stats.duplicates_collapsed == 1

    def test_member_who_moves_is_removed_from_the_old_country(self, wh):
        run_batch(wh, "day1", [member(member_id="42", country_code="USA")])
        stats = run_batch(
            wh,
            "day2",
            [member(member_id="42", country_code="IND", last_flight_date=date(2024, 1, 10))],
        )

        assert where_is(wh, "42") == ["TABLE_INDIA"]
        assert stats.moved == 1
        [move] = wh.fetch("SELECT * FROM audit.member_country_change")
        assert (move["from_country"], move["to_country"], move["batch_id"]) == (
            "USA",
            "IND",
            "day2",
        )

    def test_late_arriving_older_record_does_not_overwrite(self, wh):
        run_batch(wh, "day2", [member(member_id="42", country_code="IND")])
        stats = run_batch(
            wh,
            "day1-late",
            [member(member_id="42", country_code="USA", last_flight_date=date(2020, 1, 1))],
        )

        assert where_is(wh, "42") == ["TABLE_INDIA"]
        assert stats.stale_ignored == 1

    def test_same_country_update_replaces_the_row(self, wh):
        run_batch(wh, "day1", [member(member_id="42", tier_code="SLV")])
        run_batch(
            wh,
            "day2",
            [member(member_id="42", tier_code="GLD", last_flight_date=date(2024, 1, 10))],
        )

        [row] = wh.fetch("SELECT tier_code FROM target.table_usa WHERE member_id = '42'")
        assert row["tier_code"] == "GLD"

    def test_tie_on_flight_date_goes_to_the_newer_file(self, wh):
        run_batch(
            wh,
            "b1",
            [
                member(member_id="42", country_code="USA", file_date=date(2024, 1, 14)),
                member(member_id="42", country_code="CAN", file_date=date(2024, 1, 15)),
            ],
        )

        assert where_is(wh, "42") == ["TABLE_CANADA"]


class TestIdempotency:
    def test_rerunning_a_batch_changes_nothing(self, wh):
        batch = [member(member_id=str(i), country_code=c) for i, c in enumerate(["USA", "IND"])]
        run_batch(wh, "b1", batch)
        before = wh.country_counts()

        wh.apply_country_split("b1")

        assert wh.country_counts() == before
        assert wh.fetch("SELECT COUNT(*) AS n FROM core.member_current")[0]["n"] == 2

    def test_every_member_is_in_exactly_one_country_table(self, wh):
        run_batch(wh, "d1", [member(member_id=str(i), country_code="USA") for i in range(5)])
        run_batch(
            wh,
            "d2",
            [
                member(member_id=str(i), country_code="IND", last_flight_date=date(2024, 1, 10))
                for i in range(0, 5, 2)
            ],
        )

        assert all(len(where_is(wh, str(i))) == 1 for i in range(5))
        assert wh.country_counts() == {
            "TABLE_USA": 2,
            "TABLE_INDIA": 3,
            "TABLE_PHILIPPINES": 0,
            "TABLE_CANADA": 0,
            "TABLE_AUSTRALIA": 0,
        }
