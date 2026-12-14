from datetime import date, datetime

import pytest

from skypoints.parsing import InvalidValue, clean_text, normalize_country, parse_date


class TestCleanText:
    def test_strips_whitespace(self):
        assert clean_text("  Elena ") == "Elena"

    @pytest.mark.parametrize("token", ["", "   ", "NULL", "null", "N/A", "NA", None])
    def test_null_tokens_become_none(self, token):
        # AUS.xlsx sends the literal string "NULL" for a missing DOB
        assert clean_text(token) is None

    def test_numbers_are_stringified_without_float_noise(self):
        assert clean_text(223457) == "223457"
        assert clean_text(223457.0) == "223457"

    def test_datetimes_become_iso_dates(self):
        assert clean_text(datetime(2022, 5, 11)) == "2022-05-11"


class TestParseDate:
    def test_yyyymmdd(self):
        assert parse_date("20101012", "YYYYMMDD") == date(2010, 10, 12)

    def test_mmddyyyy(self):
        assert parse_date("03051985", "MMDDYYYY") == date(1985, 3, 5)

    def test_ddmmyyyy(self):
        assert parse_date("03051985", "DDMMYYYY") == date(1985, 5, 3)

    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("6152022", date(2022, 6, 15)),  # USA.xlsx: numeric, lost leading 0
            ("1052022", date(2022, 1, 5)),
            ("12282021", date(2021, 12, 28)),
        ],
    )
    def test_mmddyyyy_recovers_dropped_leading_zero(self, raw, expected):
        assert parse_date(raw, "MMDDYYYY") == expected

    def test_iso(self):
        assert parse_date("2022-05-11", "ISO") == date(2022, 5, 11)

    def test_native_date_objects_pass_through(self):
        assert parse_date(datetime(2022, 5, 11, 0, 0), "ISO") == date(2022, 5, 11)
        assert parse_date(date(2022, 5, 11), "YYYYMMDD") == date(2022, 5, 11)

    def test_null_is_none(self):
        assert parse_date(None, "ISO") is None
        assert parse_date("NULL", "ISO") is None

    def test_impossible_month_is_rejected_not_guessed(self):
        # AUS.xlsx: '2021-13-13'
        with pytest.raises(InvalidValue, match="2021-13-13"):
            parse_date("2021-13-13", "ISO")

    @pytest.mark.parametrize("raw", ["2022", "abcdefgh", "202201011", "20220230"])
    def test_garbage_is_rejected(self, raw):
        with pytest.raises(InvalidValue):
            parse_date(raw, "YYYYMMDD")

    def test_unknown_format_is_a_programming_error(self):
        with pytest.raises(ValueError, match="unsupported date format"):
            parse_date("20220101", "YYMMDD")


class TestNormalizeCountry:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("USA", "USA"),
            ("us", "USA"),
            ("United States", "USA"),
            ("IND", "IND"),
            ("PHIL", "PHL"),  # made-up code in the spec sample
            ("AU", "AUS"),  # alpha-2 in the spec sample
            ("CAN", "CAN"),
            (" can ", "CAN"),
        ],
    )
    def test_known_aliases(self, raw, expected):
        assert normalize_country(raw) == expected

    def test_unknown_country_raises(self):
        with pytest.raises(InvalidValue, match="ATLANTIS"):
            normalize_country("ATLANTIS")

    def test_missing_country_is_none(self):
        assert normalize_country(None) is None
