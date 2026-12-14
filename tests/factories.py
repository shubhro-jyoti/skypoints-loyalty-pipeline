from dataclasses import replace
from datetime import date

from skypoints.staging import StagedMember

_BASE = StagedMember(
    member_id="100",
    member_name="Elena",
    enrollment_date=date(2010, 10, 12),
    last_flight_date=date(2023, 12, 1),
    tier_code="GLD",
    agent_name="Sam",
    state="CA",
    country_code="USA",
    post_code=None,
    dob=date(1985, 3, 5),
    is_active="A",
    member_type=None,
    age=38,
    days_since_last_flight=45,
    is_stale_member=False,
    as_of_date=date(2024, 1, 15),
    source_system="FLATFILE",
    source_file="SKYPOINTS_MEMBER_20240115_09300000.dat",
    source_row_number=2,
    file_date=date(2024, 1, 15),
)


def member(**overrides) -> StagedMember:
    return replace(_BASE, **overrides)
