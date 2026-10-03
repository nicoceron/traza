# ENUT care fixtures

The two JSON files contain exact published rows extracted from the existing
retained `releases/native_stack_r1/data/survey-indicators/indicators.jsonl.gz`.
They are Cuadro_11 cells E13, I13, M13, Q13, U13 and Y13 for each separate ENUT
2024–2025 annex. Original canonical cell strings preserve numbers, nulls,
intervals, source hashes, locators, populations and caveats. The enclosing
tenant/actor/question are isolated test context, never customer evidence.

The registry revision follows the existing SurveyReads manifest composition;
the indicator revision is the exact retained survey-indicators manifest digest.
The discovery manifest was read from the original native-stack retained release;
its SHA-256 is
`451aa867adc83f71038a8b68d082d27f1ec3b9dc0ad47f1c7622b773c3e65dfa`.
The bound studies object SHA-256 remains
`5d11b23b19da6ca1d49c29bb791ddb7ceea7adf07d99c41eb4742c956040b298`.
These excerpts allow contract/client/SQLite/report tests without downloading
the retained discovery index or calling a source. The separate retained-data
producer test constructs the real SurveyReads owner and checks the same cells.
Neither fixture is evidence of current upstream availability, a rights decision
or an independent estimate. No values were synthesized or rounded.

## Broad published consumer fixture

`published-consumer-cells.json` contains 16 unchanged real retained rows across
all nine materialized families, including both ENUT annexes, a conditional
duration, EGIT official-publication identity, ENPH acquiring-household expense
and EMICRON nominal income. Its `inputs` pins both actual compressed indicator
files. Fixture SHA-256: `47490e83cf4cd2ae5966743737cdcf0eebd2e67d13bb01d58b59bd5001c96fc8`.
These are source excerpts, not synthetic acceptance data or complete topic
coverage. Full registry reconciliation must use the normal retained reader on
Pegasus, including its original discovery and source-cell replay closure.
