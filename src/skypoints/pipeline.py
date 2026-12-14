# runs one batch end to end. a bad file is rejected, the rest still loads

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from skypoints.models import Finding
from skypoints.redemptions import flatten, read_redemption_file
from skypoints.sources import FileRejected, file_date_from_name, read_member_file
from skypoints.staging import stage_record
from skypoints.validation import CheckResult, run_checks
from skypoints.warehouse import RedemptionStats, SplitStats, Warehouse

REDEMPTION_FILE = re.compile(r"^SKYPOINTS_REDEMPTION_\d{8}_\d{8}\.json$", re.IGNORECASE)


@dataclass
class BatchReport:
    batch_id: str
    as_of: date
    files_read: list[str] = field(default_factory=list)
    files_rejected: list[tuple[str, str]] = field(default_factory=list)
    member_rows_read: int = 0
    members_staged: int = 0
    redemption_rows: int = 0
    rejects: Counter = field(default_factory=Counter)
    warnings: Counter = field(default_factory=Counter)
    split: SplitStats | None = None
    redemptions: RedemptionStats | None = None
    country_counts: dict[str, int] = field(default_factory=dict)
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return any(c.severity == "ERROR" and not c.passed for c in self.checks)


def discover(inputs: list[Path]) -> list[Path]:
    files = []
    for p in map(Path, inputs):
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.is_file() and not f.name.startswith("."))
        else:
            files.append(p)
    return files


def run(
    inputs: list[Path], as_of: date, db_path: str = ":memory:", batch_id: str | None = None
) -> tuple[BatchReport, Warehouse]:
    batch_id = batch_id or f"batch-{datetime.now():%Y%m%dT%H%M%S}"
    report = BatchReport(batch_id=batch_id, as_of=as_of)
    wh = Warehouse(db_path)
    wh.clear_batch(batch_id)

    findings: list[Finding] = []
    member_files, redemption_files = [], []
    for path in discover(inputs):
        (redemption_files if REDEMPTION_FILE.match(path.name) else member_files).append(path)

    # members first, so the redemption orphan check sees today's members
    landing, staged = [], []
    for path in member_files:
        try:
            result = read_member_file(path)
        except FileRejected as exc:
            _reject_file(report, findings, path, exc)
            continue
        report.files_read.append(path.name)
        landing += result.records
        findings += result.findings
        for record in result.records:
            member, record_findings = stage_record(record, as_of)
            findings += record_findings
            if member is not None:
                staged.append(member)

    report.member_rows_read = len(landing)
    report.members_staged = len(staged)
    wh.load_landing(landing, batch_id)
    wh.load_staging(staged, batch_id)

    txns = []
    for path in redemption_files:
        try:
            docs, read_findings = read_redemption_file(path)
        except FileRejected as exc:
            _reject_file(report, findings, path, exc, feed="REDEMPTION")
            continue
        report.files_read.append(path.name)
        findings += read_findings
        wh.load_redemption_landing(docs, path.name, file_date_from_name(path.name), batch_id)
        for row_number, doc in docs:
            rows, doc_findings = flatten(doc, path.name, row_number)
            txns += rows
            findings += doc_findings
    report.redemption_rows = len(txns)
    wh.load_redemption_staging(txns, batch_id)

    wh.record_findings(findings, batch_id)
    report.split = wh.apply_country_split(batch_id)
    report.redemptions = wh.apply_redemptions(batch_id)
    report.country_counts = wh.country_counts()
    report.checks = run_checks(wh, batch_id)

    for f in findings:
        (report.rejects if f.severity == "ERROR" else report.warnings)[f.rule] += 1
    return report, wh


def _reject_file(report, findings, path, exc, feed="MEMBER"):
    report.files_rejected.append((path.name, str(exc)))
    findings.append(Finding("ERROR", "file_rejected", str(exc), path.name, feed=feed))


def render(report: BatchReport) -> str:
    out = [
        f"batch {report.batch_id}   as_of {report.as_of}",
        "",
        f"files read      {len(report.files_read)}: {', '.join(report.files_read) or '-'}",
    ]
    for name, reason in report.files_rejected:
        out.append(f"file REJECTED   {name}: {reason}")
    out += [
        f"member rows     {report.member_rows_read} read, {report.members_staged} staged",
        f"redemptions     {report.redemption_rows} transactions staged",
    ]
    if report.split:
        s = report.split
        out.append(
            f"country split   {s.members} members, {s.applied} applied, {s.moved} moved, "
            f"{s.duplicates_collapsed} duplicates collapsed, {s.stale_ignored} older ignored"
        )
    out += ["", "rejected (row level)"]
    out += [f"  {rule:<32}{n}" for rule, n in report.rejects.most_common()] or ["  none"]
    out += ["", "warnings (row level, rows kept)"]
    out += [f"  {rule:<32}{n}" for rule, n in report.warnings.most_common()] or ["  none"]
    out += ["", "country tables"]
    out += [f"  {table:<32}{n}" for table, n in report.country_counts.items()]
    out += ["", "data quality checks"]
    for c in report.checks:
        status = "pass" if c.passed else ("FAIL" if c.severity == "ERROR" else "warn")
        detail = f"  {c.detail}" if c.detail and not c.passed else ""
        out.append(f"  [{status}] {c.name:<34}{c.failed}/{c.checked}{detail}")
    out += ["", "RESULT: FAILED" if report.failed else "RESULT: OK"]
    return "\n".join(out)
