# AI usage

I used Claude Code while building this, mostly for profiling the sample files, drafting code and tests, and writing out the snowflake sql once the duckdb version worked.

How I used it:
- Had it dump all the sample files first and list anything odd, then went through that list myself. That became docs/data_findings.md.
- Design decisions were mine: member_id as the key, prefixing the extract ids, not merging the two Mikes, what gets rejected vs warned, comparing against core for latest-wins.
- Tests first for each part, using cases from the actual files (6152022, 2021-13-13, PHIL, AU, Mike).
- The snowflake sql can't be run without an account, so I checked it against the duckdb logic by hand.

Things it got wrong that I had to fix:
- USA rows were missing the dob key completely because each source built a different dict. Caught by a test.
- Used an IN subquery inside IFF in the snowflake staging sql, which snowflake doesn't allow there.
- The snowflake dq insert put nulls into not null columns.
- A primary key lookup was case sensitive and broke the second run on a file db. Only the end-to-end tests caught it, since unit tests use in-memory dbs.
- Twice a test failed where the code was right and the test was wrong: a fixture gave 3 members the same name, and a test put the db file in the input folder. Fixed the tests, not the code.
