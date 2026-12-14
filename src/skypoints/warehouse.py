# local duckdb version of sql/snowflake, same layers + rules

import json
from dataclasses import dataclass
from datetime import date, datetime
from importlib import resources

import duckdb

from skypoints.models import Finding, LandingRecord
from skypoints.reference import COUNTRIES
from skypoints.staging import StagedMember

STAGING_COLUMNS = [
    "member_id",
    "member_name",
    "enrollment_date",
    "last_flight_date",
    "tier_code",
    "agent_name",
    "state",
    "country_code",
    "post_code",
    "dob",
    "is_active",
    "member_type",
    "age",
    "days_since_last_flight",
    "is_stale_member",
    "as_of_date",
    "source_system",
    "source_file",
    "source_row_number",
    "file_date",
]
TARGET_COLUMNS = [c for c in STAGING_COLUMNS if c not in ("source_row_number", "file_date")]

LANDING_COLUMNS = [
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
]

# latest wins: newest flight, then newer file, then incoming over what's already in core
LATEST_WINS_ORDER = """
    last_flight_date DESC NULLS LAST,
    file_date DESC NULLS LAST,
    is_incoming DESC,
    source_file DESC,
    source_row_number DESC
"""


@dataclass(frozen=True)
class SplitStats:
    staged_rows: int
    members: int
    duplicates_collapsed: int
    applied: int
    moved: int
    stale_ignored: int


def _json_default(value):
    if isinstance(value, date | datetime):
        return value.isoformat()
    raise TypeError(type(value))


class Warehouse:
    def __init__(self, path: str = ":memory:"):
        self.con = duckdb.connect(path)
        self.con.execute(resources.files("skypoints").joinpath("sql/schema.sql").read_text())
        for _, table in COUNTRIES.values():
            self._ensure_country_table(table)

    def _ensure_country_table(self, table: str):
        # duckdb has no CREATE TABLE ... LIKE; CTAS copies columns but not the key, so add it
        self.con.execute(
            f"CREATE TABLE IF NOT EXISTS target.{table} AS "
            "SELECT * FROM target.member_country_template WITH NO DATA"
        )
        if not self._has_pk(table):
            self.con.execute(f"ALTER TABLE target.{table} ADD PRIMARY KEY (member_id)")

    def _has_pk(self, table: str) -> bool:
        return bool(
            self.con.execute(
                "SELECT 1 FROM duckdb_constraints() WHERE schema_name = 'target' "
                "AND lower(table_name) = ? AND constraint_type = 'PRIMARY KEY'",
                [table.lower()],
            ).fetchone()
        )

    def close(self):
        self.con.close()

    def fetch(self, sql: str, params: list | None = None) -> list[dict]:
        cur = self.con.execute(sql, params or [])
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]

    def scalar(self, sql: str, params: list | None = None):
        return self.con.execute(sql, params or []).fetchone()[0]

    def country_counts(self) -> dict[str, int]:
        return {
            table: self.scalar(f"SELECT COUNT(*) FROM target.{table}")
            for _, table in COUNTRIES.values()
        }

    def locate_member(self, member_id: str) -> list[str]:
        return [
            table
            for _, table in COUNTRIES.values()
            if self.scalar(f"SELECT COUNT(*) FROM target.{table} WHERE member_id = ?", [member_id])
        ]

    def clear_batch(self, batch_id: str):
        """so a batch can be rerun"""
        for table in (
            "landing.member_profile_raw",
            "landing.redemption_raw",
            "staging.member_profile",
            "staging.redemption_txn",
            "audit.rejected_record",
            "audit.data_warning",
            "audit.dq_result",
        ):
            self.con.execute(f"DELETE FROM {table} WHERE batch_id = ?", [batch_id])

    def load_landing(self, records: list[LandingRecord], batch_id: str):
        cols = [
            "record_type",
            *LANDING_COLUMNS,
            "source_system",
            "source_file",
            "source_row_number",
            "file_date",
            "batch_id",
        ]
        rows = [
            [
                "D",
                *(r.fields.get(c) for c in LANDING_COLUMNS),
                r.source_system,
                r.source_file,
                r.source_row_number,
                r.file_date,
                batch_id,
            ]
            for r in records
        ]
        self._insert("landing.member_profile_raw", cols, rows)

    def load_staging(self, members: list[StagedMember], batch_id: str):
        self.con.execute("DELETE FROM staging.member_profile WHERE batch_id = ?", [batch_id])
        cols = [*STAGING_COLUMNS, "batch_id"]
        rows = [[getattr(m, c) for c in STAGING_COLUMNS] + [batch_id] for m in members]
        self._insert("staging.member_profile", cols, rows)

    def record_findings(self, findings: list[Finding], batch_id: str):
        rejects = [
            [
                f.feed,
                f.raw.get("source_system"),
                f.source_file,
                f.source_row_number,
                f.record_key,
                f.rule,
                f.reason,
                json.dumps(f.raw, default=_json_default),
                batch_id,
            ]
            for f in findings
            if f.severity == "ERROR"
        ]
        warnings = [
            [f.feed, f.source_file, f.source_row_number, f.record_key, f.rule, f.reason, batch_id]
            for f in findings
            if f.severity == "WARN"
        ]
        self._insert(
            "audit.rejected_record",
            [
                "feed",
                "source_system",
                "source_file",
                "source_row_number",
                "record_key",
                "rule_name",
                "reason",
                "raw_record",
                "batch_id",
            ],
            rejects,
        )
        self._insert(
            "audit.data_warning",
            [
                "feed",
                "source_file",
                "source_row_number",
                "record_key",
                "rule_name",
                "reason",
                "batch_id",
            ],
            warnings,
        )

    def _insert(self, table: str, cols: list[str], rows: list[list]):
        if not rows:
            return
        placeholders = ", ".join("?" for _ in cols)
        self.con.executemany(
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})", rows
        )

    def apply_country_split(self, batch_id: str) -> SplitStats:
        """resolve batch rows against core, then upsert core + route to country tables"""
        con = self.con
        con.execute(
            "CREATE OR REPLACE TEMP TABLE incoming AS "
            "SELECT * EXCLUDE (staged_at), 1 AS is_incoming "
            "FROM staging.member_profile WHERE batch_id = ?",
            [batch_id],
        )
        con.execute(f"""
            CREATE OR REPLACE TEMP TABLE resolved AS
            WITH candidates AS (
                SELECT * FROM incoming
                UNION ALL BY NAME
                SELECT * EXCLUDE (updated_at), 0 AS is_incoming
                FROM core.member_current
                WHERE member_id IN (SELECT member_id FROM incoming)
            )
            SELECT * FROM candidates
            QUALIFY ROW_NUMBER() OVER (PARTITION BY member_id ORDER BY {LATEST_WINS_ORDER}) = 1
        """)
        con.execute(
            "CREATE OR REPLACE TEMP TABLE winners AS "
            "SELECT * EXCLUDE (is_incoming) FROM resolved WHERE is_incoming = 1"
        )

        staged_rows = self.scalar("SELECT COUNT(*) FROM incoming")
        members = self.scalar("SELECT COUNT(*) FROM resolved")
        applied = self.scalar("SELECT COUNT(*) FROM winners")

        con.begin()
        try:
            moved = con.execute(
                """
                INSERT INTO audit.member_country_change (member_id, from_country, to_country,
                                                         batch_id)
                SELECT w.member_id, c.country_code, w.country_code, ?
                FROM winners w
                JOIN core.member_current c USING (member_id)
                WHERE c.country_code <> w.country_code
                """,
                [batch_id],
            ).fetchone()[0]

            con.execute(
                "DELETE FROM core.member_current WHERE member_id IN (SELECT member_id FROM winners)"
            )
            con.execute(
                "INSERT INTO core.member_current BY NAME "
                "SELECT *, current_timestamp AS updated_at FROM winners"
            )

            cols = ", ".join(TARGET_COLUMNS)
            for code, (_, table) in COUNTRIES.items():
                con.execute(
                    f"DELETE FROM target.{table} WHERE member_id IN (SELECT member_id FROM winners)"
                )
                con.execute(
                    f"INSERT INTO target.{table} BY NAME "
                    f"SELECT {cols}, batch_id, current_timestamp AS updated_at "
                    "FROM winners WHERE country_code = ?",
                    [code],
                )
            con.commit()
        except Exception:
            con.rollback()
            raise

        return SplitStats(
            staged_rows=staged_rows,
            members=members,
            duplicates_collapsed=staged_rows - members,
            applied=applied,
            moved=moved,
            stale_ignored=members - applied,
        )
