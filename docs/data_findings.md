# data findings

Went through every sample before writing the pipeline. Notes on what I found and how I handled it.

## flat file (from the pdf)

- **Key column is Member Name in the layout.** Names aren't unique (Sam is also the agent on every row, Mike shows up twice in the extracts). Using member_id as the key.
- **Layout has 12 fields (incl. Post Code), the file has 11.** Columns are mapped by header name instead of position, post code is optional. If a mandatory column is missing from the header, the whole file is rejected.
- **Country codes are mixed.** USA, IND, PHIL, CAN, AU. Mapped to ISO 3 letter codes with an alias table. Unknown country = rejected, never a new table.
- **member_id lengths vary** (223457, 22345, 2256). Kept as text so leading zeros don't get lost, and there's a warning check for ids that don't match the usual length.
- **DOB 03051985** could be 5 Mar or 3 May. Assuming MMDDYYYY (same as the USA extract), it's configurable per source. Needs confirming.
- **The staging table in the pdf has DOB as 3051985**, so it was cast to a number. Landing is all text and staging uses DATE.
- **The staging table also lost Agent_Name** on 4 of 5 rows and has "County" instead of Country. Added a check that compares landing vs staging so dropped values get caught.
- **All flight dates are 2012** so everyone is stale. That's correct behaviour, but there's a warning when nearly 100% of a batch is stale since that usually means something's off with the dates.
- **No trailer record.** Can't tell if the file arrived complete. Parser checks a `|T|count` trailer if there is one. Worth asking the source to add it.

## excel extracts (AUS / USA / IND)

All three have different columns and none match the flat file spec:

- AUS: Unique ID, Member Name, Tier Type, Date of Birth, Date of Enrollment, Date of Flight
- USA: ID, Name, TierCode, EnrollmentDate, FlightDate (no DOB)
- IND: ID, Name, DOB, TierCode, EnrollmentDate, Individual or Corporate, Flight Date

None have a country column, it comes from the file. Each one has its own column mapping in `sources.py`.

- **IDs 1, 2, 3 are in every file but they're different people** (1 = Sam in USA, Mike in AUS, Vikas in IND). So these are local ids. Prefixed with the country: AUS-1, USA-1, IND-1.
- **Mike is USA-3 (last flight 2021-12-30) and AUS-1 (last flight 2022-08-01).** Might be one person who moved to AUS. But there's no DOB on either row and the ids are different, so I can't tell. Not merging on name, flagged as `possible_cross_country_duplicate` for someone to check. If the source sent a global member id, latest-wins would handle it.
- **USA dates are numbers without the leading zero**: 6152022, 1052022, 12282021. Padded to 8 digits and read as MMDDYYYY. 1052022 could be 01/05 or 10/5, but 01/05 is the only one where enrollment comes before the flight (01/15), so that confirms it.
- **AUS has the text "NULL" for a DOB.** Treated as null.
- **AUS has enrollment date 2021-13-13.** Not a real date. Enrollment is mandatory so the row (AUS-2, Jonnathan) is rejected.
- **IND has Individual/Corporate.** Kept as member_type. Age still calculated for corporate members, though it probably doesn't mean much for them.

## redemption json

- One document per member with an array of redemptions. Flattened to one row per transaction.
- Dates are YYYYMMDD strings, miles is an int.
- Partner "SkyPoints" is the program itself, not a partner airline. Accepted (it's in the partner reference table), unknown partners get a warning.
- Member 223457 last flew in 2012 but redeemed in Jan 2024, so they're "stale" but clearly still active. Implemented the rule as written (flight date only), but this should go back to the business.
- Redemptions can arrive before the member does, since the feeds are separate. Those are kept and flagged as orphans, not dropped.

## questions for the business

1. Are member ids global across countries? The extracts say no.
2. DOB in the flat file: MMDDYYYY or DDMMYYYY?
3. Should redemptions count as activity for the stale flag?
4. Members with an unknown country: reject (current) or hold somewhere?
5. When someone moves country, does their history need to move too or just the current row?
