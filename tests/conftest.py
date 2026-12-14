from datetime import date
from pathlib import Path

import openpyxl
import pytest

SAMPLES = Path(__file__).resolve().parent.parent / "data" / "samples"
FLAT_SAMPLE = SAMPLES / "SKYPOINTS_MEMBER_20240115_09300000.dat"
JSON_SAMPLE = SAMPLES / "SKYPOINTS_REDEMPTION_20240115_09300000.json"

HEADER = (
    "|H|Member_Name|Member_Id|Enrollment_Date|Last_Flight_Date|Tier_Code"
    "|Agent_Name|State|Country|DOB|Is_Active"
)

AS_OF = date(2024, 1, 15)


@pytest.fixture
def write_flat(tmp_path):
    """Write a flat file with the standard header and the given detail lines."""

    def _write(lines, name="SKYPOINTS_MEMBER_20240116_10000000.dat", header=HEADER):
        path = tmp_path / name
        body = ([header] if header else []) + list(lines)
        path.write_text("\n".join(body) + "\n")
        return path

    return _write


@pytest.fixture
def write_xlsx(tmp_path):
    def _write(name, rows):
        wb = openpyxl.Workbook()
        ws = wb.active
        for row in rows:
            ws.append(row)
        path = tmp_path / name
        wb.save(path)
        return path

    return _write
