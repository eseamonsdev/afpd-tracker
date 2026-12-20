# Utah County completed-transcript snapshot, December 19

This set reconciles 1,934 completed three-pass records in `utah-county-radio`
captured at December 19, 2026, 6:15:40 p.m. Mountain (01:15:40 UTC December 20).
The workers continue independently. Later results are outside this snapshot.

The 36 talkgroup/date files contain selected calls from 21 talkgroups. They are
not full-day archives and do not establish complete reception. A matching radio
ID alone does not verify an agency, officer or speaker. Some traffic belongs to
other agencies and includes fire/medical pages.

Each record keeps its three original ASR passes, confidence indicators, settings
signature, R2 source key and verified audio hash. The `transcript` is a
conservative text reconciliation: the original is an alignment anchor, not a
winning vote. Unresolved differences are bracketed and the alternatives remain
in `source_passes`. Short divergent replies retain explicitly labeled candidate
wording. Candidate wording is not a claim about what was actually spoken.
The 198 individual editorial decisions are keyed by call ID in the accompanying
decision file. All candidate wording was read chronologically per talkgroup;
common radio terminology and nearby exchanges informed those decisions.

No independent audio listening or human verification is claimed. There are
1,211 entries marked `needs_review`. Some dispatch acknowledgements, numbers,
names, ages, addresses, medical terms and possible tones remain uncertain even
where a model supplied confident-looking text. Repeated or context-derived text
can be a model artifact. All verification flags remain false.

The user explicitly approved including sensitive content in the public staging
repository. No content is withheld solely because it is sensitive. Existing
canonical transcripts, main, D1, site visibility and live R2 checkpoints are
unchanged. These files are review records, not website publication. The original
audio remains in `utah-county-radio`.

The report is `findings/utah-county-reconciliation-2026-12-19.json`. The helper
`scripts/reconcile_utah_county_snapshot.py` validates identities and regenerates
these records from the frozen source rows, snapshot-key list and decision map.

