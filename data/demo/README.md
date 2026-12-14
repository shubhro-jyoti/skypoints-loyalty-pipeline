# day 2 demo data

Run after the samples (`make demo` does both).

Member file:
- Ravi 223458 now in `US` with a newer flight -> moves from TABLE_INDIA to TABLE_USA, shows up in audit.member_country_change
- Elena 223457 in CAN but with an older flight (2011) -> ignored, she stays in USA
- Mateo 223459 new flight + tier PLT -> his row in TABLE_PHILIPPINES gets updated
- Aiko 300001 country JPN -> rejected, unknown country
- Liam 300002 no enrollment date -> rejected
- Zara 300003 tier DIAM, DOB 13131990, active flag Y -> loaded, DOB set to null, 3 warnings
- Omar 300004 only 9 fields -> rejected, not shifted into the wrong columns
- trailer says 7 rows, which matches

Redemption file (ndjson):
- RX10092 goes from PENDING to COMPLETED
- RX20002 has -100 miles -> that txn rejected, RX20001 in the same doc still loads
- member 999999 doesn't exist -> kept as an orphan, also unknown partner "Mystery Air"
- last line isn't valid json -> only that line rejected
