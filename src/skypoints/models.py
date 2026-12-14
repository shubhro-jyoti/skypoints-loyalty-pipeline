from dataclasses import dataclass, field
from datetime import date
from typing import Literal

Severity = Literal["ERROR", "WARN"]

# every source gets mapped onto these
MEMBER_COLUMNS = (
    "member_name",
    "member_id",
    "enrollment_date",
    "last_flight_date",
    "tier_code",
    "agent_name",
    "state",
    "country",
    "post_code",
    "dob",
    "is_active",
    "member_type",
)
MANDATORY_MEMBER_COLUMNS = ("member_name", "member_id", "enrollment_date")


@dataclass(frozen=True)
class LandingRecord:
    """a source row mapped to canonical columns, values still raw text"""

    source_system: str
    source_file: str
    source_row_number: int
    file_date: date | None
    fields: dict[str, str | None]


@dataclass(frozen=True)
class Finding:
    """ERROR on a row means reject it, WARN means keep it and report"""

    severity: Severity
    rule: str
    reason: str
    source_file: str
    source_row_number: int | None = None
    record_key: str | None = None
    feed: str = "MEMBER"
    raw: dict = field(default_factory=dict)


@dataclass
class ReadResult:
    records: list[LandingRecord] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
