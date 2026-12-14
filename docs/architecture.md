# architecture

```
source -> s3 -> snowpipe -> LANDING (text + file/row lineage)
                               |  stream
                               v
                            STAGING (typed, age, stale)   -> AUDIT.REJECTED_RECORD
                               |  latest wins vs core
                               v
                            CORE.MEMBER_CURRENT           -> AUDIT.MEMBER_COUNTRY_CHANGE
                               |
          TABLE_USA / TABLE_INDIA / TABLE_AUSTRALIA / TABLE_PHILIPPINES / TABLE_CANADA

LANDING.REDEMPTION_RAW (variant) -> flatten -> STAGING.REDEMPTION_TXN -> CORE.REDEMPTION_CURRENT
                                                                     -> left join members -> V_MEMBER_REDEMPTION
```

The excel extracts can't be loaded with COPY. The python adapter converts them to the canonical columns and drops them on the stage as csv/parquet. Everything after landing doesn't care where a row came from.

## file naming

- `SKYPOINTS_MEMBER_<YYYYMMDD>_<HHMMSSTT>.dat`
- `SKYPOINTS_REDEMPTION_<YYYYMMDD>_<HHMMSSTT>.json`

The date in the name is used as a tie-breaker for latest-wins. The header is matched by column name. If there's a trailer, it has to match the row count or the file is rejected. A row with the wrong number of fields gets rejected, it never gets shifted into the wrong columns.

## billions of rows a day

- **Snowpipe auto-ingest**, one file at a time as it lands. Better if the source sends files of ~100-250MB compressed. Snowpipe's load history also stops the same file loading twice.
- **Landing is transient and all varchar**, with `ON_ERROR = CONTINUE`. The files on the stage are the real copy, so there's no point paying for fail-safe on landing. One bad value shouldn't fail a whole COPY.
- **Append-only streams** so each run only sees new rows. The stream is drained once into a work table and everything reads from that.
- **All set based.** `INSERT ALL` sends good rows to staging and bad rows to rejects in one pass. Dedup with `QUALIFY ROW_NUMBER()`.
- **MERGE only touches members whose incoming row actually wins**, so cost follows how much changed that day, not the total number of members. Core is clustered on member_id so the merge can prune.
- **Movers are deleted only from their previous country table**, not from all five.
- **JSON** stays as VARIANT in landing and gets flattened once into typed columns. Could add search optimisation on txn_id / member_id if there are lots of point lookups.
- **Tasks** trigger on `SYSTEM$STREAM_HAS_DATA` and run serverless. A failed hard check fails the task and an alert goes out.
- **Reruns** are safe. Everything is keyed by batch (file) and is either delete+insert or MERGE.

## things I'd do differently / next

- Honestly, at this volume I'd rather have one member table plus a secure view per country (`where country_code = 'IND'`) instead of 5 physical tables. A move becomes a single update and a member can't end up in two tables. Row access policies can restrict each country team to its own rows. I built physical tables because that's what the brief asked for. Since they're all derived from core, switching later is easy.
- SCD2 history on members, so redemptions can be joined to the member's tier at the time of the txn.
- A mapping from extract ids (AUS-1) to global member ids. Until that exists, extract members can't be matched to redemptions.
- Masking policies on name and DOB.
