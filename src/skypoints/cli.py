import argparse
import sys
from datetime import date
from pathlib import Path

from skypoints.pipeline import render, run


def _query(args) -> int:
    from skypoints.warehouse import Warehouse

    wh = Warehouse(args.db)
    try:
        cur = wh.con.execute(args.sql)
        names = [d[0] for d in cur.description]
        rows = cur.fetchall()
    finally:
        wh.close()
    widths = [max(len(str(v)) for v in [n, *(r[i] for r in rows)]) for i, n in enumerate(names)]
    print("  ".join(n.ljust(w) for n, w in zip(names, widths, strict=True)))
    for row in rows:
        print("  ".join(str(v).ljust(w) for v, w in zip(row, widths, strict=True)))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skypoints", description="SkyPoints member pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="process member/redemption files as one batch")
    p_run.add_argument("inputs", nargs="+", type=Path, help="files or directories")
    p_run.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=date.today(),
        help="date Age and Stale_Member are computed against (YYYY-MM-DD)",
    )
    p_run.add_argument("--db", default="out/skypoints.duckdb", help="duckdb file")
    p_run.add_argument("--batch-id", help="reuse to rerun a batch idempotently")

    p_query = sub.add_parser("query", help="run SQL against the local warehouse")
    p_query.add_argument("sql")
    p_query.add_argument("--db", default="out/skypoints.duckdb")

    args = parser.parse_args(argv)
    if args.command == "query":
        return _query(args)

    if args.db != ":memory:":
        Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    report, wh = run(args.inputs, args.as_of, args.db, args.batch_id)
    wh.close()
    print(render(report))
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
