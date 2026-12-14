# landing -> staging. reject only what can't be trusted/routed, warn on the rest

from dataclasses import asdict, dataclass
from datetime import date

from skypoints.models import MANDATORY_MEMBER_COLUMNS, Finding, LandingRecord
from skypoints.parsing import InvalidValue, normalize_country, parse_date
from skypoints.reference import ACTIVE_FLAGS, MEMBER_TYPES, STALE_AFTER_DAYS, TIERS
from skypoints.sources import SPECS_BY_NAME

MAX_LENGTH = {
    "member_name": 255,
    "member_id": 18,
    "tier_code": 5,
    "agent_name": 255,
    "state": 5,
    "post_code": 10,
    "is_active": 1,
    "member_type": 1,
}
MAX_PLAUSIBLE_AGE = 120


@dataclass(frozen=True)
class StagedMember:
    member_id: str
    member_name: str
    enrollment_date: date
    last_flight_date: date | None
    tier_code: str | None
    agent_name: str | None
    state: str | None
    country_code: str
    post_code: str | None
    dob: date | None
    is_active: str | None
    member_type: str | None
    age: int | None
    days_since_last_flight: int
    is_stale_member: bool
    as_of_date: date
    source_system: str
    source_file: str
    source_row_number: int
    file_date: date | None

    def as_row(self) -> dict:
        return asdict(self)


def compute_age(dob: date | None, as_of: date) -> int | None:
    if dob is None:
        return None
    had_birthday = (as_of.month, as_of.day) >= (dob.month, dob.day)
    return as_of.year - dob.year - (0 if had_birthday else 1)


def staleness(last_flight: date | None, enrollment: date, as_of: date) -> tuple[int, bool]:
    """never flown -> count from enrollment"""
    days = (as_of - (last_flight or enrollment)).days
    return days, days > STALE_AFTER_DAYS


def stage_record(rec: LandingRecord, as_of: date) -> tuple[StagedMember | None, list[Finding]]:
    f = rec.fields
    errors: list[Finding] = []
    warnings: list[Finding] = []

    def finding(severity, rule, reason):
        return Finding(
            severity,
            rule,
            reason,
            rec.source_file,
            rec.source_row_number,
            f.get("member_id"),
            raw=dict(f),
        )

    for column in MANDATORY_MEMBER_COLUMNS:
        if f.get(column) is None:
            errors.append(finding("ERROR", "mandatory_field_missing", f"{column} is missing"))

    for column, limit in MAX_LENGTH.items():
        value = f.get(column)
        if value is not None and len(value) > limit:
            errors.append(
                finding("ERROR", "field_too_long", f"{column} is {len(value)} chars, max {limit}")
            )

    country_code = None
    if f.get("country") is None:
        errors.append(finding("ERROR", "country_missing", "no country: member can't be routed"))
    else:
        try:
            country_code = normalize_country(f["country"])
        except InvalidValue as exc:
            errors.append(finding("ERROR", "unknown_country", str(exc)))

    date_formats = SPECS_BY_NAME[rec.source_system].date_formats
    dates: dict[str, date | None] = {}
    for column in ("enrollment_date", "last_flight_date", "dob"):
        try:
            dates[column] = parse_date(f.get(column), date_formats.get(column, "ISO"))
        except InvalidValue as exc:
            dates[column] = None
            mandatory = column in MANDATORY_MEMBER_COLUMNS
            severity = "ERROR" if mandatory else "WARN"
            note = "" if mandatory else "; set to null"
            target = errors if mandatory else warnings
            target.append(finding(severity, "invalid_date", f"{column}: {exc}{note}"))

    if errors:
        return None, errors

    enrollment, last_flight, dob = (
        dates["enrollment_date"],
        dates["last_flight_date"],
        dates["dob"],
    )

    if dob is not None and dob > as_of:
        warnings.append(finding("WARN", "dob_in_future", f"dob {dob} after {as_of}; set to null"))
        dob = None
    if dob is not None and dob > enrollment:
        warnings.append(finding("WARN", "dob_after_enrollment", f"dob {dob} > {enrollment}"))
    age = compute_age(dob, as_of)
    if age is not None and age > MAX_PLAUSIBLE_AGE:
        warnings.append(finding("WARN", "implausible_age", f"age {age}"))

    if last_flight is not None and last_flight < enrollment:
        warnings.append(
            finding("WARN", "flight_before_enrollment", f"last flight {last_flight} < {enrollment}")
        )
    if last_flight is not None and last_flight > as_of:
        warnings.append(
            finding("WARN", "flight_date_in_future", f"last flight {last_flight} > {as_of}")
        )

    if f.get("tier_code") is not None and f["tier_code"] not in TIERS:
        warnings.append(finding("WARN", "unknown_tier", f"tier {f['tier_code']!r}"))
    if f.get("is_active") is not None and f["is_active"] not in ACTIVE_FLAGS:
        warnings.append(finding("WARN", "invalid_active_flag", f"is_active {f['is_active']!r}"))
    if f.get("member_type") is not None and f["member_type"] not in MEMBER_TYPES:
        warnings.append(finding("WARN", "invalid_member_type", f"member_type {f['member_type']!r}"))

    days, stale = staleness(last_flight, enrollment, as_of)
    member = StagedMember(
        member_id=f["member_id"],
        member_name=f["member_name"],
        enrollment_date=enrollment,
        last_flight_date=last_flight,
        tier_code=f.get("tier_code"),
        agent_name=f.get("agent_name"),
        state=f.get("state"),
        country_code=country_code,
        post_code=f.get("post_code"),
        dob=dob,
        is_active=f.get("is_active"),
        member_type=f.get("member_type"),
        age=age,
        days_since_last_flight=days,
        is_stale_member=stale,
        as_of_date=as_of,
        source_system=rec.source_system,
        source_file=rec.source_file,
        source_row_number=rec.source_row_number,
        file_date=rec.file_date,
    )
    return member, warnings
