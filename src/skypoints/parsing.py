# value parsing. raises InvalidValue instead of guessing - caller decides reject vs null

from datetime import date, datetime

from skypoints.reference import COUNTRY_ALIASES

NULL_TOKENS = {"", "NULL", "N/A", "NA", "NONE"}

# format name -> (strptime pattern, expected digit length or None)
_DATE_FORMATS = {
    "YYYYMMDD": ("%Y%m%d", 8),
    "MMDDYYYY": ("%m%d%Y", 8),
    "DDMMYYYY": ("%d%m%Y", 8),
    "ISO": ("%Y-%m-%d", None),
}


class InvalidValue(ValueError):
    pass


def clean_text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    return None if text.upper() in NULL_TOKENS else text


def parse_date(value: object, fmt: str) -> date | None:
    if fmt not in _DATE_FORMATS:
        raise ValueError(f"unsupported date format: {fmt}")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    text = clean_text(value)
    if text is None:
        return None

    pattern, length = _DATE_FORMATS[fmt]
    if length is not None:
        if not text.isdigit() or len(text) > length:
            raise InvalidValue(f"{text!r} is not a {fmt} date")
        # USA.xlsx stores dates as numbers so 06152022 comes in as 6152022
        if len(text) == length - 1 and fmt in ("MMDDYYYY", "DDMMYYYY"):
            text = "0" + text
        if len(text) != length:
            raise InvalidValue(f"{text!r} is not a {fmt} date")
    try:
        return datetime.strptime(text, pattern).date()
    except ValueError as exc:
        raise InvalidValue(f"{text!r} is not a valid {fmt} date") from exc


def normalize_country(value: object) -> str | None:
    text = clean_text(value)
    if text is None:
        return None
    code = COUNTRY_ALIASES.get(text.upper())
    if code is None:
        raise InvalidValue(f"unknown country {text!r}")
    return code
