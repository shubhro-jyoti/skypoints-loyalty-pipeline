from datetime import date

import pytest

from skypoints.sources import FileRejected, read_member_file, spec_for

from conftest import FLAT_SAMPLE, HEADER, SAMPLES


class TestFlatFile:
    def test_reads_every_detail_record_from_spec_sample(self):
        result = read_member_file(FLAT_SAMPLE)

        assert [r.fields["member_id"] for r in result.records] == [
            "223457",
            "223458",
            "223459",
            "22345",
            "2256",
        ]
        assert result.findings == []

    def test_landing_keeps_raw_text(self):
        elena = read_member_file(FLAT_SAMPLE).records[0]

        assert elena.fields["dob"] == "03051985"  # zero kept (PDF staging lost it)
        assert elena.fields["country"] == "USA"
        assert elena.fields["agent_name"] == "Sam"
        assert elena.fields["post_code"] is None  # in the layout, not in the file

    def test_lineage(self):
        mateo = read_member_file(FLAT_SAMPLE).records[2]

        assert mateo.source_system == "FLATFILE"
        assert mateo.source_file == FLAT_SAMPLE.name
        assert mateo.source_row_number == 4  # header is line 1
        assert mateo.file_date == date(2024, 1, 15)

    def test_columns_are_mapped_by_header_name_not_position(self, write_flat):
        header = "|H|Member_Id|Member_Name|Enrollment_Date|Country"
        path = write_flat(["|D|900001|Asha|20200101|IND"], header=header)

        record = read_member_file(path).records[0]

        assert record.fields["member_id"] == "900001"
        assert record.fields["member_name"] == "Asha"

    def test_post_code_is_accepted_when_sent(self, write_flat):
        header = HEADER + "|Post_Code"
        path = write_flat(["|D|Asha|900001|20200101||GLD||KA|IND|01011990|A|56001"], header=header)

        assert read_member_file(path).records[0].fields["post_code"] == "56001"

    def test_short_row_is_rejected_not_shifted(self, write_flat):
        path = write_flat(
            [
                "|D|Elena|223457|20101012|20121013|GLD|Sam|CA|USA|03051985|A",
                "|D|Ravi|223458|20101012|20121013|SLV|TN|IND|03051985|A",  # agent missing
            ]
        )

        result = read_member_file(path)

        assert [r.fields["member_id"] for r in result.records] == ["223457"]
        [finding] = result.findings
        assert finding.rule == "column_count_mismatch"
        assert finding.severity == "ERROR"
        assert finding.source_row_number == 3

    def test_unknown_record_type_is_rejected(self, write_flat):
        path = write_flat(["|X|junk"])

        assert read_member_file(path).findings[0].rule == "unknown_record_type"

    def test_missing_header_rejects_file(self, write_flat):
        path = write_flat(["|D|Elena|223457|20101012"], header=None)

        with pytest.raises(FileRejected, match="header"):
            read_member_file(path)

    def test_unknown_header_column_rejects_file(self, write_flat):
        path = write_flat([], header=HEADER + "|Shoe_Size")

        with pytest.raises(FileRejected, match="Shoe_Size"):
            read_member_file(path)

    def test_missing_mandatory_header_column_rejects_file(self, write_flat):
        path = write_flat([], header="|H|Member_Name|Enrollment_Date")

        with pytest.raises(FileRejected, match="member_id"):
            read_member_file(path)

    def test_trailer_count_must_match(self, write_flat):
        good = write_flat(["|D|Elena|223457|20101012|20121013|GLD|Sam|CA|USA|03051985|A", "|T|1"])
        bad = write_flat(
            ["|D|Elena|223457|20101012|20121013|GLD|Sam|CA|USA|03051985|A", "|T|2"],
            name="SKYPOINTS_MEMBER_20240117_10000000.dat",
        )

        assert len(read_member_file(good).records) == 1
        with pytest.raises(FileRejected, match="trailer"):
            read_member_file(bad)


class TestCountryExtracts:
    def test_aus(self):
        records = read_member_file(SAMPLES / "AUS.xlsx").records
        mike, jonnathan, cristina = records

        assert [r.fields["member_id"] for r in records] == ["AUS-1", "AUS-2", "AUS-3"]
        assert {r.fields["country"] for r in records} == {"AUS"}
        assert mike.fields["dob"] is None  # literal "NULL" in the sheet
        assert jonnathan.fields["enrollment_date"] == "2021-13-13"  # raw; staging rejects it
        assert cristina.fields["dob"] == "1998-03-12"
        assert cristina.source_row_number == 4

    def test_usa_numeric_dates_land_as_text(self):
        sam = read_member_file(SAMPLES / "USA.xlsx").records[0]

        assert sam.fields["member_id"] == "USA-1"
        assert sam.fields["enrollment_date"] == "6152022"
        assert sam.fields["dob"] is None  # usa extract has no dob column

    def test_ind_member_type(self):
        records = read_member_file(SAMPLES / "IND.xlsx").records

        assert [r.fields["member_type"] for r in records] == ["I", "C", "I"]
        assert records[1].fields["member_name"] == "Rahul"

    def test_local_ids_do_not_collide_across_countries(self):
        ids = [
            r.fields["member_id"]
            for name in ("AUS.xlsx", "USA.xlsx", "IND.xlsx")
            for r in read_member_file(SAMPLES / name).records
        ]

        assert len(ids) == len(set(ids)) == 9

    def test_extract_missing_mandatory_column_rejects_file(self, write_xlsx):
        path = write_xlsx("USA.xlsx", [("ID", "TierCode"), (1, "GLD")])

        with pytest.raises(FileRejected, match="member_name"):
            read_member_file(path)

    def test_unexpected_extract_column_is_warned_and_ignored(self, write_xlsx):
        path = write_xlsx(
            "USA.xlsx",
            [
                ("ID", "Name", "TierCode", "EnrollmentDate", "FlightDate", "Email"),
                (1, "Sam", "PLT", 6152022, 8202022, "sam@example.com"),
            ],
        )

        result = read_member_file(path)

        assert len(result.records) == 1
        assert result.findings[0].rule == "unexpected_column"
        assert result.findings[0].severity == "WARN"

    def test_blank_rows_are_skipped(self, write_xlsx):
        path = write_xlsx(
            "USA.xlsx",
            [
                ("ID", "Name", "TierCode", "EnrollmentDate", "FlightDate"),
                (1, "Sam", "PLT", 6152022, 8202022),
                (None, None, None, None, None),
            ],
        )

        assert len(read_member_file(path).records) == 1


def test_unrecognised_file_name_is_refused(tmp_path):
    with pytest.raises(FileRejected, match="no source spec"):
        spec_for(tmp_path / "members_final_v2.csv")
