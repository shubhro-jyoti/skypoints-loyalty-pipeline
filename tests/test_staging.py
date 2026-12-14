from datetime import date

import pytest

from skypoints.models import LandingRecord
from skypoints.sources import read_member_file
from skypoints.staging import compute_age, stage_record, staleness

from conftest import AS_OF, FLAT_SAMPLE, SAMPLES


def landing(**overrides):
    fields = {
        "member_name": "Elena",
        "member_id": "223457",
        "enrollment_date": "20101012",
        "last_flight_date": "20231201",
        "tier_code": "GLD",
        "agent_name": "Sam",
        "state": "CA",
        "country": "USA",
        "post_code": None,
        "dob": "03051985",
        "is_active": "A",
        "member_type": None,
    }
    fields.update(overrides)
    return LandingRecord("FLATFILE", "f.dat", 2, date(2024, 1, 15), fields)


def rules(findings):
    return sorted(f.rule for f in findings)


class TestAge:
    @pytest.mark.parametrize(
        "dob, as_of, expected",
        [
            (date(1985, 3, 5), date(2024, 1, 15), 38),
            (date(1990, 1, 15), date(2024, 1, 15), 34),  # birthday today
            (date(1990, 1, 16), date(2024, 1, 15), 33),  # birthday tomorrow
            (date(2000, 2, 29), date(2023, 2, 28), 22),  # leap-day births
            (date(2000, 2, 29), date(2023, 3, 1), 23),
        ],
    )
    def test_whole_years(self, dob, as_of, expected):
        assert compute_age(dob, as_of) == expected

    def test_unknown_dob(self):
        assert compute_age(None, AS_OF) is None


class TestStaleness:
    def test_exactly_90_days_is_not_stale(self):
        assert staleness(date(2023, 10, 17), date(2010, 1, 1), AS_OF) == (90, False)

    def test_91_days_is_stale(self):
        assert staleness(date(2023, 10, 16), date(2010, 1, 1), AS_OF) == (91, True)

    def test_never_flown_falls_back_to_enrollment(self):
        assert staleness(None, date(2024, 1, 1), AS_OF) == (14, False)
        assert staleness(None, date(2020, 1, 1), AS_OF)[1] is True


class TestStageRecord:
    def test_happy_path_types_and_derives(self):
        member, findings = stage_record(landing(), AS_OF)

        assert findings == []
        assert member.member_id == "223457"
        assert member.enrollment_date == date(2010, 10, 12)
        assert member.dob == date(1985, 3, 5)
        assert member.country_code == "USA"
        assert member.age == 38
        assert member.days_since_last_flight == 45
        assert member.is_stale_member is False
        assert member.as_of_date == AS_OF

    @pytest.mark.parametrize("column", ["member_name", "member_id", "enrollment_date"])
    def test_missing_mandatory_field_rejects(self, column):
        member, findings = stage_record(landing(**{column: None}), AS_OF)

        assert member is None
        assert rules(findings) == ["mandatory_field_missing"]
        assert findings[0].severity == "ERROR"

    def test_invalid_mandatory_date_rejects(self):
        member, findings = stage_record(landing(enrollment_date="20211313"), AS_OF)

        assert member is None
        assert rules(findings) == ["invalid_date"]

    def test_invalid_optional_date_is_nulled_and_warned(self):
        member, findings = stage_record(landing(dob="99999999"), AS_OF)

        assert member.dob is None and member.age is None
        assert rules(findings) == ["invalid_date"]
        assert findings[0].severity == "WARN"

    def test_unknown_country_rejects(self):
        member, findings = stage_record(landing(country="ATLANTIS"), AS_OF)

        assert member is None
        assert rules(findings) == ["unknown_country"]

    def test_missing_country_rejects_because_it_cannot_be_routed(self):
        member, findings = stage_record(landing(country=None), AS_OF)

        assert member is None
        assert rules(findings) == ["country_missing"]

    def test_member_id_longer_than_spec_rejects(self):
        member, findings = stage_record(landing(member_id="1" * 19), AS_OF)

        assert member is None
        assert rules(findings) == ["field_too_long"]

    @pytest.mark.parametrize(
        "overrides, rule",
        [
            ({"tier_code": "DIAM"}, "unknown_tier"),
            ({"is_active": "Y"}, "invalid_active_flag"),
            ({"member_type": "X"}, "invalid_member_type"),
            ({"last_flight_date": "20091231"}, "flight_before_enrollment"),
            ({"last_flight_date": "20240301"}, "flight_date_in_future"),
            ({"dob": "01011890"}, "implausible_age"),
            ({"dob": "01012015"}, "dob_after_enrollment"),
        ],
    )
    def test_suspicious_values_warn_but_load(self, overrides, rule):
        member, findings = stage_record(landing(**overrides), AS_OF)

        assert member is not None
        assert rule in rules(findings)
        assert all(f.severity == "WARN" for f in findings)

    def test_future_dob_is_nulled(self):
        member, findings = stage_record(landing(dob="01012030"), AS_OF)

        assert member.dob is None and member.age is None
        assert "dob_in_future" in rules(findings)

    def test_findings_carry_lineage(self):
        _, [finding] = stage_record(landing(member_id=None), AS_OF)

        assert (finding.source_file, finding.source_row_number) == ("f.dat", 2)
        assert finding.raw["member_name"] == "Elena"


class TestSampleData:
    def test_flat_file_sample_is_all_stale_as_of_feed_date(self):
        staged = [stage_record(r, AS_OF)[0] for r in read_member_file(FLAT_SAMPLE).records]

        assert {m.country_code for m in staged} == {"USA", "IND", "PHL", "CAN", "AUS"}
        assert all(m.is_stale_member for m in staged)  # last flights are all 2012
        assert {m.age for m in staged} == {38}

    def test_aus_bad_enrollment_date_is_the_only_reject(self):
        results = [stage_record(r, AS_OF) for r in read_member_file(SAMPLES / "AUS.xlsx").records]

        rejected = [f for m, fs in results if m is None for f in fs]
        assert [(f.record_key, f.rule) for f in rejected] == [("AUS-2", "invalid_date")]

    def test_usa_numeric_dates_parse(self):
        sam, _ = stage_record(read_member_file(SAMPLES / "USA.xlsx").records[0], AS_OF)

        assert sam.enrollment_date == date(2022, 6, 15)
        assert sam.last_flight_date == date(2022, 8, 20)
        assert sam.age is None
