# one adapter per source layout. everything after this is source-agnostic

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import openpyxl

from skypoints.models import (
    MANDATORY_MEMBER_COLUMNS,
    MEMBER_COLUMNS,
    Finding,
    LandingRecord,
    ReadResult,
)
from skypoints.parsing import clean_text


class FileRejected(Exception):
    pass


@dataclass(frozen=True)
class SourceSpec:
    name: str
    file_pattern: str  # regex on the file name
    column_map: dict[str, str]  # source header -> canonical column
    date_formats: dict[str, str]  # canonical date column -> parsing.parse_date format
    country: str | None = None  # single-country extracts don't carry a country column
    id_prefix: str | None = None  # extracts use local ids (1, 2, 3 in every file)
    strict_columns: bool = True  # unknown column: reject file (True) or warn and ignore (False)


FLATFILE = SourceSpec(
    name="FLATFILE",
    file_pattern=r"^SKYPOINTS_MEMBER_\d{8}_\d{8}\.dat$",
    column_map={
        "Member_Name": "member_name",
        "Member_Id": "member_id",
        "Enrollment_Date": "enrollment_date",
        "Last_Flight_Date": "last_flight_date",
        "Tier_Code": "tier_code",
        "Agent_Name": "agent_name",
        "State": "state",
        "Country": "country",
        "Post_Code": "post_code",
        "DOB": "dob",
        "Is_Active": "is_active",
    },
    date_formats={
        "enrollment_date": "YYYYMMDD",
        "last_flight_date": "YYYYMMDD",
        "dob": "MMDDYYYY",  # assumed - could be DDMMYYYY, need to confirm
    },
)

AUS_XLSX = SourceSpec(
    name="AUS_XLSX",
    file_pattern=r"^AUS.*\.xlsx$",
    column_map={
        "Unique ID": "member_id",
        "Member Name": "member_name",
        "Tier Type": "tier_code",
        "Date of Birth": "dob",
        "Date of Enrollment": "enrollment_date",
        "Date of Flight": "last_flight_date",
    },
    date_formats={"enrollment_date": "ISO", "last_flight_date": "ISO", "dob": "ISO"},
    country="AUS",
    id_prefix="AUS-",
    strict_columns=False,
)

USA_XLSX = SourceSpec(
    name="USA_XLSX",
    file_pattern=r"^USA.*\.xlsx$",
    column_map={
        "ID": "member_id",
        "Name": "member_name",
        "TierCode": "tier_code",
        "EnrollmentDate": "enrollment_date",
        "FlightDate": "last_flight_date",
    },
    date_formats={"enrollment_date": "MMDDYYYY", "last_flight_date": "MMDDYYYY"},
    country="USA",
    id_prefix="USA-",
    strict_columns=False,
)

IND_XLSX = SourceSpec(
    name="IND_XLSX",
    file_pattern=r"^IND.*\.xlsx$",
    column_map={
        "ID": "member_id",
        "Name": "member_name",
        "DOB": "dob",
        "TierCode": "tier_code",
        "EnrollmentDate": "enrollment_date",
        "Individual or Corporate": "member_type",
        "Flight Date": "last_flight_date",
    },
    date_formats={"enrollment_date": "ISO", "last_flight_date": "ISO", "dob": "ISO"},
    country="IND",
    id_prefix="IND-",
    strict_columns=False,
)

SPECS = (FLATFILE, AUS_XLSX, USA_XLSX, IND_XLSX)
SPECS_BY_NAME = {s.name: s for s in SPECS}

_FILE_DATE = re.compile(r"_(\d{8})_\d{8}\.")


def spec_for(path: Path) -> SourceSpec:
    for spec in SPECS:
        if re.match(spec.file_pattern, path.name, flags=re.IGNORECASE):
            return spec
    raise FileRejected(f"{path.name}: no source spec matches this file name")


def file_date_from_name(name: str):
    m = _FILE_DATE.search(name)
    return datetime.strptime(m.group(1), "%Y%m%d").date() if m else None


def read_member_file(path: Path) -> ReadResult:
    path = Path(path)
    spec = spec_for(path)
    if path.suffix.lower() == ".xlsx":
        return _read_extract(path, spec)
    return _read_flat_file(path, spec)


def _map_header(spec: SourceSpec, header: list[str], source_file: str):
    mapping, findings, unknown = {}, [], []
    for pos, name in enumerate(header):
        canonical = spec.column_map.get(name)
        if canonical:
            mapping[pos] = canonical
        else:
            unknown.append(name)

    if unknown and spec.strict_columns:
        raise FileRejected(f"{source_file}: header has unknown columns {unknown}")
    for name in unknown:
        findings.append(
            Finding(
                "WARN", "unexpected_column", f"column {name!r} is not mapped; ignored", source_file
            )
        )

    provided = set(mapping.values()) | ({"country"} if spec.country else set())
    missing = [c for c in MANDATORY_MEMBER_COLUMNS if c not in provided]
    if missing:
        raise FileRejected(f"{source_file}: header is missing mandatory columns {missing}")
    return mapping, findings


def _record(spec, path, row_number, file_date, mapping, values) -> LandingRecord:
    fields: dict[str, str | None] = dict.fromkeys(MEMBER_COLUMNS)
    for pos, column in mapping.items():
        fields[column] = clean_text(values[pos])
    if spec.country:
        fields["country"] = spec.country
    if spec.id_prefix and fields.get("member_id") is not None:
        fields["member_id"] = spec.id_prefix + fields["member_id"]
    return LandingRecord(spec.name, path.name, row_number, file_date, fields)


def _read_flat_file(path: Path, spec: SourceSpec) -> ReadResult:
    result = ReadResult()
    file_date = file_date_from_name(path.name)
    mapping = None
    detail_count = 0
    trailer_count = None

    with path.open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            line = line.rstrip("\r\n")
            if not line.strip():
                continue
            parts = line.split("|")
            if parts and parts[0] == "":
                parts = parts[1:]  # records start with a leading pipe
            record_type, values = parts[0], parts[1:]

            if record_type == "H":
                if mapping is not None:
                    raise FileRejected(f"{path.name}: second header at line {line_no}")
                mapping, findings = _map_header(spec, values, path.name)
                header_width = len(values)
                result.findings.extend(findings)
            elif mapping is None:
                raise FileRejected(f"{path.name}: first record must be the |H| header")
            elif record_type == "D":
                detail_count += 1
                if len(values) != header_width:
                    result.findings.append(
                        Finding(
                            "ERROR",
                            "column_count_mismatch",
                            f"expected {header_width} fields, got {len(values)}",
                            path.name,
                            line_no,
                            raw={"line": line},
                        )
                    )
                    continue
                result.records.append(_record(spec, path, line_no, file_date, mapping, values))
            elif record_type == "T":
                trailer_count = int(values[0]) if values and values[0].isdigit() else -1
            else:
                result.findings.append(
                    Finding(
                        "ERROR",
                        "unknown_record_type",
                        f"record type {record_type!r}",
                        path.name,
                        line_no,
                        raw={"line": line},
                    )
                )

    if mapping is None:
        raise FileRejected(f"{path.name}: no |H| header record")
    if trailer_count is not None and trailer_count != detail_count:
        raise FileRejected(
            f"{path.name}: trailer says {trailer_count} detail records, file has {detail_count}"
        )
    return result


def _read_extract(path: Path, spec: SourceSpec) -> ReadResult:
    result = ReadResult()
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        rows = wb.worksheets[0].iter_rows(values_only=True)
        header_row = next(rows, None)
        if header_row is None:
            raise FileRejected(f"{path.name}: empty workbook")
        header = [str(h).strip() if h is not None else "" for h in header_row]
        mapping, findings = _map_header(spec, header, path.name)
        result.findings.extend(findings)

        for row_number, values in enumerate(rows, start=2):
            if all(clean_text(v) is None for v in values):
                continue
            values = list(values) + [None] * (len(header) - len(values))
            result.records.append(_record(spec, path, row_number, None, mapping, values))
    finally:
        wb.close()
    return result
