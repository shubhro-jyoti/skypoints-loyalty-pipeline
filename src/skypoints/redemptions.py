# redemption json -> one row per txn. bad doc drops the doc, bad txn drops only the txn

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from skypoints.models import Finding
from skypoints.parsing import InvalidValue, clean_text, parse_date
from skypoints.reference import PARTNERS, REDEMPTION_STATUSES
from skypoints.sources import FileRejected

TXN_MANDATORY = ("txn_id", "txn_date", "partner", "miles_redeemed", "status")


@dataclass(frozen=True)
class RedemptionTxn:
    txn_id: str
    member_id: str
    feed_date: date
    txn_date: date
    partner: str
    miles_redeemed: int
    status: str
    source_file: str


def read_redemption_file(path: Path) -> tuple[list[tuple[int, object]], list[Finding]]:
    """single object, array, or ndjson"""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    try:
        parsed = json.loads(text)
        docs = list(enumerate(parsed, start=1)) if isinstance(parsed, list) else [(1, parsed)]
        return docs, []
    except json.JSONDecodeError:
        pass

    docs, findings = [], []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            docs.append((line_no, json.loads(line)))
        except json.JSONDecodeError as exc:
            findings.append(
                Finding(
                    "ERROR",
                    "invalid_json",
                    str(exc),
                    path.name,
                    line_no,
                    feed="REDEMPTION",
                    raw={"line": line[:1000]},
                )
            )
    if not docs:
        raise FileRejected(f"{path.name}: not valid JSON, JSON array or NDJSON")
    return docs, findings


def _miles(value) -> int:
    if isinstance(value, bool):
        raise InvalidValue(f"miles_redeemed {value!r} is not a number")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if not isinstance(value, int):
        raise InvalidValue(f"miles_redeemed {value!r} is not a whole number")
    if value <= 0:
        raise InvalidValue(f"miles_redeemed {value} must be positive")
    return value


def flatten(
    document: object, source_file: str, source_row_number: int
) -> tuple[list[RedemptionTxn], list[Finding]]:
    def finding(severity, rule, reason, key=None, raw=None):
        return Finding(
            severity,
            rule,
            reason,
            source_file,
            source_row_number,
            key,
            feed="REDEMPTION",
            raw=raw if raw is not None else {},
        )

    if not isinstance(document, dict):
        return [], [finding("ERROR", "invalid_structure", "document is not a JSON object")]

    member_id = clean_text(document.get("member_id"))
    if member_id is None:
        return [], [
            finding("ERROR", "mandatory_field_missing", "member_id is missing", raw=document)
        ]
    if clean_text(document.get("feed_date")) is None:
        return [], [
            finding("ERROR", "mandatory_field_missing", "feed_date is missing", member_id, document)
        ]
    try:
        feed_date = parse_date(document["feed_date"], "YYYYMMDD")
    except InvalidValue as exc:
        return [], [finding("ERROR", "invalid_date", f"feed_date: {exc}", member_id, document)]

    redemptions = document.get("redemptions", [])
    if not isinstance(redemptions, list):
        return [], [
            finding(
                "ERROR", "invalid_structure", "redemptions is not an array", member_id, document
            )
        ]

    rows, findings = [], []
    for item in redemptions:
        if not isinstance(item, dict):
            findings.append(
                finding(
                    "ERROR",
                    "invalid_structure",
                    "transaction is not an object",
                    member_id,
                    {"member_id": member_id, "txn": item},
                )
            )
            continue
        key = clean_text(item.get("txn_id")) or member_id
        raw = {"member_id": member_id, "feed_date": document["feed_date"], **item}

        missing = [c for c in TXN_MANDATORY if clean_text(item.get(c)) is None]
        if missing:
            findings.append(
                finding(
                    "ERROR", "mandatory_field_missing", f"{', '.join(missing)} missing", key, raw
                )
            )
            continue
        try:
            txn_date = parse_date(item["txn_date"], "YYYYMMDD")
        except InvalidValue as exc:
            findings.append(finding("ERROR", "invalid_date", f"txn_date: {exc}", key, raw))
            continue
        try:
            miles = _miles(item["miles_redeemed"])
        except InvalidValue as exc:
            findings.append(finding("ERROR", "invalid_miles", str(exc), key, raw))
            continue

        status = clean_text(item["status"]).upper()
        partner = clean_text(item["partner"])
        if status not in REDEMPTION_STATUSES:
            findings.append(finding("WARN", "unknown_status", f"status {status!r}", key))
        if partner not in PARTNERS:
            findings.append(finding("WARN", "unknown_partner", f"partner {partner!r}", key))
        if txn_date > feed_date:
            findings.append(
                finding("WARN", "txn_after_feed_date", f"txn {txn_date} > feed {feed_date}", key)
            )

        rows.append(
            RedemptionTxn(
                txn_id=clean_text(item["txn_id"]),
                member_id=member_id,
                feed_date=feed_date,
                txn_date=txn_date,
                partner=partner,
                miles_redeemed=miles,
                status=status,
                source_file=source_file,
            )
        )
    return rows, findings
