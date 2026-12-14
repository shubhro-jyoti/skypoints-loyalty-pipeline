import json
from datetime import date

import pytest

from skypoints.redemptions import flatten, read_redemption_file
from skypoints.sources import FileRejected, read_member_file
from skypoints.staging import stage_record
from skypoints.warehouse import Warehouse

from conftest import AS_OF, FLAT_SAMPLE, JSON_SAMPLE
from factories import member


def doc(**overrides):
    d = {
        "member_id": "223457",
        "feed_date": "20240115",
        "redemptions": [
            {
                "txn_id": "RX1",
                "txn_date": "20240110",
                "partner": "AeroLink",
                "miles_redeemed": 12000,
                "status": "COMPLETED",
            },
        ],
    }
    d.update(overrides)
    return d


def txn(**overrides):
    t = {
        "txn_id": "RX1",
        "txn_date": "20240110",
        "partner": "AeroLink",
        "miles_redeemed": 12000,
        "status": "COMPLETED",
    }
    t.update(overrides)
    return t


def rules(findings):
    return sorted(f.rule for f in findings)


class TestReadFile:
    def test_spec_sample_is_one_document(self):
        docs, findings = read_redemption_file(JSON_SAMPLE)

        assert len(docs) == 1 and findings == []
        assert docs[0][1]["member_id"] == "223457"

    def test_json_array_and_ndjson_are_accepted(self, tmp_path):
        array = tmp_path / "SKYPOINTS_REDEMPTION_20240116_00000000.json"
        array.write_text(json.dumps([doc(), doc(member_id="223458")]))
        ndjson = tmp_path / "SKYPOINTS_REDEMPTION_20240117_00000000.json"
        ndjson.write_text(json.dumps(doc()) + "\n" + json.dumps(doc(member_id="2")) + "\n")

        assert len(read_redemption_file(array)[0]) == 2
        assert len(read_redemption_file(ndjson)[0]) == 2

    def test_one_corrupt_ndjson_line_rejects_only_that_line(self, tmp_path):
        path = tmp_path / "SKYPOINTS_REDEMPTION_20240116_00000000.json"
        path.write_text(json.dumps(doc()) + "\n{not json\n" + json.dumps(doc()) + "\n")

        docs, findings = read_redemption_file(path)

        assert len(docs) == 2
        assert rules(findings) == ["invalid_json"]
        assert findings[0].source_row_number == 2

    def test_unreadable_file_is_rejected(self, tmp_path):
        path = tmp_path / "SKYPOINTS_REDEMPTION_20240116_00000000.json"
        path.write_text("[{broken")

        with pytest.raises(FileRejected):
            read_redemption_file(path)


class TestFlatten:
    def test_one_row_per_transaction_with_parent_fields(self):
        docs, _ = read_redemption_file(JSON_SAMPLE)

        rows, findings = flatten(docs[0][1], "f.json", 1)

        assert findings == []
        assert [(r.txn_id, r.member_id, r.feed_date, r.miles_redeemed, r.status) for r in rows] == [
            ("RX10091", "223457", date(2024, 1, 15), 12000, "COMPLETED"),
            ("RX10092", "223457", date(2024, 1, 15), 5000, "PENDING"),
        ]
        assert rows[0].txn_date == date(2024, 1, 10)

    def test_numeric_member_id_is_kept_as_text(self):
        rows, _ = flatten(doc(member_id=2256), "f.json", 1)

        assert rows[0].member_id == "2256"

    @pytest.mark.parametrize(
        "overrides, rule",
        [
            ({"member_id": None}, "mandatory_field_missing"),
            ({"feed_date": "2024-01-15"}, "invalid_date"),
            ({"redemptions": "RX1"}, "invalid_structure"),
        ],
    )
    def test_bad_parent_rejects_the_whole_document(self, overrides, rule):
        rows, findings = flatten(doc(**overrides), "f.json", 1)

        assert rows == []
        assert rules(findings) == [rule]

    @pytest.mark.parametrize(
        "overrides, rule",
        [
            ({"txn_id": None}, "mandatory_field_missing"),
            ({"txn_date": "20241345"}, "invalid_date"),
            ({"miles_redeemed": -500}, "invalid_miles"),
            ({"miles_redeemed": 0}, "invalid_miles"),
            ({"miles_redeemed": "lots"}, "invalid_miles"),
            ({"miles_redeemed": 12.5}, "invalid_miles"),
            ({"partner": None}, "mandatory_field_missing"),
        ],
    )
    def test_bad_transaction_is_rejected_alone(self, overrides, rule):
        rows, findings = flatten(
            doc(redemptions=[txn(**overrides), txn(txn_id="RX2")]), "f.json", 1
        )

        assert [r.txn_id for r in rows] == ["RX2"]
        assert rules(findings) == [rule]
        assert findings[0].severity == "ERROR"

    @pytest.mark.parametrize(
        "overrides, rule",
        [
            ({"status": "LOST"}, "unknown_status"),
            ({"partner": "Mystery Air"}, "unknown_partner"),
            ({"txn_date": "20240120"}, "txn_after_feed_date"),
        ],
    )
    def test_suspicious_transaction_is_kept_and_warned(self, overrides, rule):
        rows, findings = flatten(doc(redemptions=[txn(**overrides)]), "f.json", 1)

        assert len(rows) == 1
        assert rules(findings) == [rule]
        assert findings[0].severity == "WARN"

    def test_miles_as_numeric_string_is_accepted(self):
        rows, _ = flatten(doc(redemptions=[txn(miles_redeemed="12000")]), "f.json", 1)

        assert rows[0].miles_redeemed == 12000

    def test_empty_redemptions_is_fine(self):
        assert flatten(doc(redemptions=[]), "f.json", 1) == ([], [])


class TestWarehouse:
    @pytest.fixture
    def wh(self):
        w = Warehouse(":memory:")
        staged = [stage_record(r, AS_OF)[0] for r in read_member_file(FLAT_SAMPLE).records]
        w.load_staging(staged, "m1")
        w.apply_country_split("m1")
        yield w
        w.close()

    def load(self, wh, batch_id, documents):
        rows = [r for d in documents for r in flatten(d, "f.json", 1)[0]]
        wh.load_redemption_staging(rows, batch_id)
        return wh.apply_redemptions(batch_id)

    def test_join_back_to_member_profile(self, wh):
        docs, _ = read_redemption_file(JSON_SAMPLE)
        self.load(wh, "r1", [d for _, d in docs])

        rows = wh.fetch(
            "SELECT txn_id, member_name, country_code, tier_code, is_orphan "
            "FROM core.v_member_redemption ORDER BY txn_id"
        )

        assert rows == [
            {
                "txn_id": "RX10091",
                "member_name": "Elena",
                "country_code": "USA",
                "tier_code": "GLD",
                "is_orphan": False,
            },
            {
                "txn_id": "RX10092",
                "member_name": "Elena",
                "country_code": "USA",
                "tier_code": "GLD",
                "is_orphan": False,
            },
        ]

    def test_redemption_for_unknown_member_is_kept_as_orphan(self, wh):
        self.load(wh, "r1", [doc(member_id="999999")])

        [row] = wh.fetch("SELECT member_name, is_orphan FROM core.v_member_redemption")
        assert row == {"member_name": None, "is_orphan": True}

    def test_orphan_heals_when_the_member_arrives_later(self, wh):
        self.load(wh, "r1", [doc(member_id="555")])
        wh.load_staging([member(member_id="555", country_code="IND")], "m2")
        wh.apply_country_split("m2")

        [row] = wh.fetch("SELECT country_code, is_orphan FROM core.v_member_redemption")
        assert row == {"country_code": "IND", "is_orphan": False}

    def test_status_progression_keeps_the_latest_feed(self, wh):
        self.load(wh, "r1", [doc(redemptions=[txn(status="PENDING")])])
        self.load(wh, "r2", [doc(feed_date="20240116", redemptions=[txn(status="COMPLETED")])])

        rows = wh.fetch("SELECT txn_id, status FROM core.redemption_current")
        assert rows == [{"txn_id": "RX1", "status": "COMPLETED"}]

    def test_older_feed_does_not_regress_status(self, wh):
        self.load(wh, "r2", [doc(feed_date="20240116", redemptions=[txn(status="COMPLETED")])])
        self.load(wh, "r1", [doc(redemptions=[txn(status="PENDING")])])

        assert wh.fetch("SELECT status FROM core.redemption_current") == [{"status": "COMPLETED"}]
