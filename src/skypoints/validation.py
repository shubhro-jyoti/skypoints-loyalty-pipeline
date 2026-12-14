# batch level checks. ERROR = invariant, fails the batch. WARN = for a human to look at

from collections.abc import Callable
from dataclasses import dataclass

from skypoints.reference import COUNTRIES

STALE_RATE_ALERT = 0.95

TEXT_COLUMNS = (
    "member_name",
    "tier_code",
    "agent_name",
    "state",
    "post_code",
    "is_active",
    "member_type",
)


@dataclass(frozen=True)
class CheckResult:
    name: str
    severity: str
    table: str
    failed: int
    checked: int
    detail: str = ""

    @property
    def passed(self) -> bool:
        return self.failed == 0


Check = Callable[["Warehouse", str], CheckResult]  # noqa: F821
CHECKS: list[Check] = []


def check(fn: Check) -> Check:
    CHECKS.append(fn)
    return fn


def _all_targets_sql() -> str:
    return " UNION ALL ".join(
        f"SELECT '{table}' AS table_name, '{code}' AS expected_country, * FROM target.{table}"
        for code, (_, table) in COUNTRIES.items()
    )


def _sample(wh, sql, params=None, limit=10) -> str:
    rows = wh.con.execute(f"{sql} LIMIT {limit}", params or []).fetchall()
    return ", ".join(str(r[0]) for r in rows)


@check
def landing_reconciles(wh, batch_id):
    """every landed row ends up staged or rejected"""
    base = """
        FROM landing.member_profile_raw l
        WHERE l.batch_id = ?
          AND NOT EXISTS (SELECT 1 FROM staging.member_profile s
                          WHERE s.batch_id = l.batch_id AND s.source_file = l.source_file
                            AND s.source_row_number = l.source_row_number)
          AND NOT EXISTS (SELECT 1 FROM audit.rejected_record r
                          WHERE r.batch_id = l.batch_id AND r.source_file = l.source_file
                            AND r.source_row_number = l.source_row_number)
    """
    failed = wh.scalar(f"SELECT COUNT(*) {base}", [batch_id])
    checked = wh.scalar(
        "SELECT COUNT(*) FROM landing.member_profile_raw WHERE batch_id = ?", [batch_id]
    )
    detail = _sample(wh, f"SELECT l.source_file || ':' || l.source_row_number {base}", [batch_id])
    return CheckResult(
        "landing_reconciles", "ERROR", "staging.member_profile", failed, checked, detail
    )


@check
def column_dropped_in_staging(wh, batch_id):
    """value in landing but null in staging (pdf staging lost agent_name)"""
    dropped = " OR ".join(f"(l.{c} IS NOT NULL AND s.{c} IS NULL)" for c in TEXT_COLUMNS)
    per_column = ", ".join(
        f"COUNT(*) FILTER (WHERE l.{c} IS NOT NULL AND s.{c} IS NULL)" for c in TEXT_COLUMNS
    )
    row = wh.con.execute(
        f"""
        SELECT COUNT(*) FILTER (WHERE {dropped}), COUNT(*), {per_column}
        FROM staging.member_profile s
        JOIN landing.member_profile_raw l
          ON l.batch_id = s.batch_id AND l.source_file = s.source_file
         AND l.source_row_number = s.source_row_number
        WHERE s.batch_id = ?
        """,
        [batch_id],
    ).fetchone()
    detail = ", ".join(f"{c}={n}" for c, n in zip(TEXT_COLUMNS, row[2:], strict=True) if n)
    return CheckResult(
        "column_dropped_in_staging", "ERROR", "staging.member_profile", row[0], row[1], detail
    )


@check
def duplicate_member_in_file(wh, batch_id):
    """latest-wins handles it, but the source shouldn't be sending dupes"""
    sql = """
        SELECT source_file || ':' || member_id FROM staging.member_profile WHERE batch_id = ?
        GROUP BY source_file, member_id HAVING COUNT(*) > 1
    """
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})", [batch_id])
    checked = wh.scalar(
        "SELECT COUNT(*) FROM staging.member_profile WHERE batch_id = ?", [batch_id]
    )
    return CheckResult(
        "duplicate_member_in_file",
        "WARN",
        "staging.member_profile",
        failed,
        checked,
        _sample(wh, sql, [batch_id]),
    )


@check
def member_id_length_outlier(wh, batch_id):
    """e.g. 22345 / 2256 in a file of 6 digit ids"""
    sql = """
        WITH modal AS (
            SELECT source_system, mode(length(member_id)) AS usual
            FROM staging.member_profile WHERE batch_id = ? GROUP BY source_system
        )
        SELECT s.member_id FROM staging.member_profile s JOIN modal m USING (source_system)
        WHERE s.batch_id = ? AND length(s.member_id) <> m.usual
        ORDER BY s.member_id
    """
    params = [batch_id, batch_id]
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})", params)
    checked = wh.scalar(
        "SELECT COUNT(*) FROM staging.member_profile WHERE batch_id = ?", [batch_id]
    )
    return CheckResult(
        "member_id_length_outlier",
        "WARN",
        "staging.member_profile",
        failed,
        checked,
        _sample(wh, sql, params),
    )


@check
def stale_rate_anomaly(wh, batch_id):
    """~everyone stale usually means bad dates or wrong as_of"""
    stale, total = wh.con.execute(
        "SELECT COUNT(*) FILTER (WHERE is_stale_member), COUNT(*) FROM staging.member_profile "
        "WHERE batch_id = ?",
        [batch_id],
    ).fetchone()
    rate = stale / total if total else 0
    return CheckResult(
        "stale_rate_anomaly",
        "WARN",
        "staging.member_profile",
        int(total > 0 and rate >= STALE_RATE_ALERT),
        total,
        f"{stale}/{total} stale ({rate:.0%})",
    )


@check
def member_in_exactly_one_country(wh, batch_id):
    sql = f"""
        SELECT member_id FROM ({_all_targets_sql()})
        GROUP BY member_id HAVING COUNT(*) > 1 ORDER BY member_id
    """
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})")
    checked = wh.scalar(f"SELECT COUNT(DISTINCT member_id) FROM ({_all_targets_sql()})")
    return CheckResult(
        "member_in_exactly_one_country", "ERROR", "target.*", failed, checked, _sample(wh, sql)
    )


@check
def target_country_matches_table(wh, batch_id):
    sql = f"""
        SELECT table_name || ':' || member_id || '=' || country_code
        FROM ({_all_targets_sql()}) WHERE country_code <> expected_country
    """
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})")
    checked = wh.scalar(f"SELECT COUNT(*) FROM ({_all_targets_sql()})")
    return CheckResult(
        "target_country_matches_table", "ERROR", "target.*", failed, checked, _sample(wh, sql)
    )


@check
def target_key_unique(wh, batch_id):
    """snowflake doesn't enforce PKs"""
    sql = f"""
        SELECT table_name || ':' || member_id FROM ({_all_targets_sql()})
        GROUP BY table_name, member_id HAVING COUNT(*) > 1
    """
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})")
    checked = wh.scalar(f"SELECT COUNT(*) FROM ({_all_targets_sql()})")
    return CheckResult("target_key_unique", "ERROR", "target.*", failed, checked, _sample(wh, sql))


@check
def target_mandatory_not_null(wh, batch_id):
    sql = f"""
        SELECT table_name || ':' || COALESCE(member_id, '<null>') FROM ({_all_targets_sql()})
        WHERE member_id IS NULL OR member_name IS NULL OR enrollment_date IS NULL
           OR country_code IS NULL
    """
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})")
    checked = wh.scalar(f"SELECT COUNT(*) FROM ({_all_targets_sql()})")
    return CheckResult(
        "target_mandatory_not_null", "ERROR", "target.*", failed, checked, _sample(wh, sql)
    )


@check
def core_matches_targets(wh, batch_id):
    sql = f"""
        SELECT 'missing:' || c.member_id FROM core.member_current c
        WHERE NOT EXISTS (SELECT 1 FROM ({_all_targets_sql()}) t
                          WHERE t.member_id = c.member_id AND t.country_code = c.country_code)
        UNION ALL
        SELECT 'extra:' || t.member_id || '@' || t.table_name FROM ({_all_targets_sql()}) t
        WHERE NOT EXISTS (SELECT 1 FROM core.member_current c
                          WHERE c.member_id = t.member_id AND c.country_code = t.country_code)
    """
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})")
    checked = wh.scalar("SELECT COUNT(*) FROM core.member_current")
    return CheckResult(
        "core_matches_targets", "ERROR", "core.member_current", failed, checked, _sample(wh, sql)
    )


@check
def member_name_not_unique(wh, batch_id):
    """spec says name is the key - this is why it isn't"""
    sql = """
        SELECT member_name || ' (' || string_agg(member_id, ', ' ORDER BY member_id) || ')'
        FROM core.member_current GROUP BY member_name
        HAVING COUNT(DISTINCT member_id) > 1
    """
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})")
    checked = wh.scalar("SELECT COUNT(DISTINCT member_name) FROM core.member_current")
    return CheckResult(
        "member_name_not_unique", "WARN", "core.member_current", failed, checked, _sample(wh, sql)
    )


@check
def possible_cross_country_duplicate(wh, batch_id):
    """mike is USA-3 and AUS-1, no dob. could be one person who moved - flag, don't merge"""
    sql = """
        SELECT any_value(member_name) || ' (' ||
               string_agg(member_id || '/' || country_code, ', ' ORDER BY member_id) || ')'
        FROM core.member_current
        GROUP BY lower(trim(member_name))
        HAVING COUNT(DISTINCT country_code) > 1 AND COUNT(DISTINCT dob) <= 1
    """
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})")
    checked = wh.scalar("SELECT COUNT(*) FROM core.member_current")
    return CheckResult(
        "possible_cross_country_duplicate",
        "WARN",
        "core.member_current",
        failed,
        checked,
        _sample(wh, sql),
    )


@check
def orphan_redemption(wh, batch_id):
    sql = """
        SELECT r.txn_id || '->' || r.member_id FROM core.redemption_current r
        LEFT JOIN core.member_current m ON m.member_id = r.member_id
        WHERE r.batch_id = ? AND m.member_id IS NULL
    """
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})", [batch_id])
    checked = wh.scalar(
        "SELECT COUNT(*) FROM core.redemption_current WHERE batch_id = ?", [batch_id]
    )
    return CheckResult(
        "orphan_redemption",
        "WARN",
        "core.redemption_current",
        failed,
        checked,
        _sample(wh, sql, [batch_id]),
    )


@check
def conflicting_duplicate_txn(wh, batch_id):
    sql = """
        SELECT txn_id FROM staging.redemption_txn WHERE batch_id = ?
        GROUP BY txn_id HAVING COUNT(DISTINCT member_id || '|' || miles_redeemed) > 1
    """
    failed = wh.scalar(f"SELECT COUNT(*) FROM ({sql})", [batch_id])
    checked = wh.scalar(
        "SELECT COUNT(DISTINCT txn_id) FROM staging.redemption_txn WHERE batch_id = ?",
        [batch_id],
    )
    return CheckResult(
        "conflicting_duplicate_txn",
        "WARN",
        "staging.redemption_txn",
        failed,
        checked,
        _sample(wh, sql, [batch_id]),
    )


def run_checks(wh, batch_id: str) -> list[CheckResult]:
    results = [c(wh, batch_id) for c in CHECKS]
    wh.con.execute("DELETE FROM audit.dq_result WHERE batch_id = ?", [batch_id])
    wh.con.executemany(
        "INSERT INTO audit.dq_result (batch_id, check_name, severity, table_name, failed_count, "
        "checked_count, passed, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            [batch_id, r.name, r.severity, r.table, r.failed, r.checked, r.passed, r.detail]
            for r in results
        ],
    )
    return results
