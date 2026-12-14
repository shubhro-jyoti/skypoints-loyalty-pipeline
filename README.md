# skypoints-loyalty-pipeline

Incubyte data engineer assessment. Loads SkyPoints member files (pipe-delimited flat file + the AUS/USA/IND excel extracts) and the partner redemption json, splits members into per-country tables with "latest record wins" when someone moves.

## running it

```
make setup
make test
make demo     # loads data/samples as day 1, then data/demo/day2
.venv/bin/skypoints query "select * from core.v_member_redemption"
```

## what's where

- `sql/snowflake/` - the snowflake version (DDL, staging load, country split, json flatten, validations, tasks). numbered in the order you'd run them.
- `src/skypoints/` - the same pipeline in python + duckdb so it runs locally. this is what the tests cover and what I'll demo.
- `docs/data_findings.md` - issues I found in the sample files and what I did about each one.
- `docs/architecture.md` - how this would run at billions of rows/day.

I don't have a snowflake account, so the snowflake sql hasn't been run against a real instance. The logic is the same as the duckdb version which is tested.

| deliverable | files |
|---|---|
| 1. DDL | `sql/snowflake/00` - `06` |
| 2. staging + Age / Stale_Member | `07_load_staging.sql`, `staging.py` |
| 3. country split, latest wins | `08_country_split.sql`, `warehouse.py` (`apply_country_split`) |
| 4. json flatten + join | `09_redemptions.sql`, `redemptions.py` |
| 5. validations | row level in `staging.py` / `redemptions.py`, batch level in `10_validations.sql` / `validation.py` |
| 6. demo | `make demo`, see `data/demo/README.md` |

## things I noticed in the data

Full list in `docs/data_findings.md`. The ones that changed the design:

- The spec says Member Name is the key column, but names repeat (there are two Mikes). I used member_id.
- The three excel files all use ids 1, 2, 3 for different people, so I prefix them with the country (`AUS-1`, `USA-1`).
- Mike is in both USA and AUS with no DOB. Could be the same person who moved, could be two people. I didn't want to merge on name, so he gets flagged for review instead.
- Dates come in 4 different shapes. USA stored them as numbers and lost the leading zero (`6152022`), AUS has `2021-13-13`. I don't try to fix bad dates, those rows get rejected.
- Countries are a mix of codes (`AU`, `PHIL`, `CAN`), mapped through an alias table. Unknown countries get rejected.
- The staging table in the pdf lost Agent_Name and turned DOB into a number, so there's a check that nothing in landing goes null in staging.

## main decisions

**Layers.** landing (all text + source file/row) -> staging (typed, Age, Stale_Member) -> core.member_current (one row per member) -> country tables. Rejects, warnings, dq results and country moves go to `audit`.

**Reject vs warn.** A row is only rejected if it can't be trusted or routed: missing mandatory field, bad enrollment date, unknown country, field too long. Anything just odd (unknown tier, DOB after enrollment, etc.) is loaded and logged as a warning.

**Age / stale** are calculated against an `as_of` date passed in, not today's date, so reruns give the same result. Stale = more than 90 days since last flight. If someone never flew I count from enrollment.

**Latest wins.** Newest last_flight_date wins, then the newer file. Incoming rows are compared against what's already in core, not just within the batch, so a late older file can't move someone back. When a member moves they're deleted from the old country table and the move is logged in `audit.member_country_change`.

**Redemptions** are upserted on txn_id so a PENDING txn can later become COMPLETED, and an older feed can't overwrite a newer status.

**Joining redemptions to members.** Join on member_id to `core.member_current`, not a union of the 5 country tables, since core already has exactly one current row per member. It's a left join because the two feeds come in separately and a redemption can show up before its member. Those rows show `is_orphan = true` and match up on their own once the member arrives. If we needed "what tier was the member when they redeemed" we'd need a SCD2 history table, which I haven't built.

**Validations.** Hard checks fail the batch (non-zero exit):

- landing = staged + rejected
- no column dropped in staging
- each member in exactly one country table
- rows in the right table
- unique keys (snowflake doesn't enforce PKs)
- core matches the country tables

Soft checks only report: duplicate member in a file, odd id lengths, almost everyone stale, name not unique, possible cross-country duplicate, orphan / conflicting redemptions.

## open questions

At the bottom of `docs/data_findings.md`. Mainly: are member ids global across countries, is DOB MMDDYYYY or DDMMYYYY, and should redemption activity count when deciding if a member is stale.
