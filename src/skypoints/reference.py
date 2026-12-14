# keep in sync with sql/snowflake/02_reference.sql

COUNTRIES: dict[str, tuple[str, str]] = {
    # code: (name, target table)
    "USA": ("United States", "TABLE_USA"),
    "IND": ("India", "TABLE_INDIA"),
    "AUS": ("Australia", "TABLE_AUSTRALIA"),
    "PHL": ("Philippines", "TABLE_PHILIPPINES"),
    "CAN": ("Canada", "TABLE_CANADA"),
}

COUNTRY_ALIASES: dict[str, str] = {
    "USA": "USA",
    "US": "USA",
    "UNITED STATES": "USA",
    "IND": "IND",
    "IN": "IND",
    "INDIA": "IND",
    "AUS": "AUS",
    "AU": "AUS",
    "AUSTRALIA": "AUS",
    "PHL": "PHL",
    "PH": "PHL",
    "PHIL": "PHL",
    "PHILIPPINES": "PHL",
    "CAN": "CAN",
    "CA": "CAN",
    "CANADA": "CAN",
}

TIERS: dict[str, str] = {"SLV": "Silver", "GLD": "Gold", "PLT": "Platinum"}

PARTNERS: dict[str, bool] = {"AeroLink": False, "SkyPoints": True}  # name: is_internal

ACTIVE_FLAGS = {"A", "I"}
MEMBER_TYPES = {"I", "C"}
REDEMPTION_STATUSES = {"PENDING", "COMPLETED", "CANCELLED", "REVERSED"}

STALE_AFTER_DAYS = 90


def target_table(country_code: str) -> str:
    return COUNTRIES[country_code][1]
