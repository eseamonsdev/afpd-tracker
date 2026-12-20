# County audio and three-pass transcription

The `Transcribe Utah County audio to R2` workflow is separate from AFPD's
Git-backed checkpoints. An explicit request-file push on staging or a manual
dispatch freezes currently saved complete and partial metadata from
`utah-county-radio`. Collection is not triggered. All audio, snapshots,
checkpoints and progress stay in that bucket; no archive output is committed
or uploaded as a GitHub artifact. `contents: read` and checkout without stored
credentials prevent this workflow from pushing results.

The preparation job unions matching source call IDs, rejects changed identities,
keeps partial coverage labels and preserves all distinct call IDs even when
multiple source entries share an audio URL. Approximately 200 target calls per
shard are transcribed with up to 20 concurrent standard hosted runners, subject
to GitHub account capacity. Preceding context comes from the same talkgroup/day,
including across shard boundaries. The pinned AFPD small.en engine, filtering,
token limits and context settings are reused without changing AFPD behavior.

County audio requests use an atomic R2 reservation to permit at most one request
start per second across all county workers. HTTP429 saves a shared cooldown.
HTTP401/403 saves `locks/county-source-audio-halt.json` and stops all new county
source requests, including future preparation jobs. The halt must be reviewed
and explicitly cleared after source access is resolved; it never expires or
retries a denial automatically. Already verified audio and passes remain saved.
This reservation coordinates this county workflow; it does not alter unrelated
existing AFPD jobs. Audio is validated by ffprobe and verified after uploading by
SHA256 and size. Temporary audio is removed per target clip, including failures.

Each original, filtered and context pass is checkpointed immediately. Re-running
failed jobs resumes passes with matching settings and audio identity. Results
are raw ASR candidates, not reconciled or human-validated transcripts. Individual
source errors remain in per-shard progress rather than being silently omitted.

R2 locations:

- `transcription-runs/REQUEST/plan.json`: immutable source/shard/settings plan.
- `transcription-runs/REQUEST/inputs/GROUP/DATE.json`: deduplicated input metadata.
- `transcription-runs/REQUEST/shards/PART.json`: live shard counts and errors.
- `transcription-runs/REQUEST/status.json`: final aggregate progress.
- `dcfems/GROUP/DATE/FILENAME.m4a`: verified source audio.
- `dcfems/GROUP/DATE/audio-metadata/CALL_ID.json`: audio hash/size/provenance.
- `dcfems/GROUP/DATE/transcription/SETTINGS_SHA/CALL_ID.json`: resumable passes.

The final report job takes the shared county archive lock and updates audio
fields in existing canonical manifests and their index. It never converts a
partial source day into a verified complete one, changes a saved transcript,
or modifies the public website.

## December 19 client identification repair

The county downloader introduced December 3 did not send the descriptive
`afpd-tracker-archive/1.0` User-Agent already used by the main downloader since
October 12. The December 14 county transcription run failed on its first source
audio request. On December 19, a controlled request to the metadata-specified
`media2.openmhz.com` URL returned 403/error 1010 with Python's default client
identification and 200 with the archive identification. The 24.448-second sample
was validated independently in the workspace and on GitHub-hosted run
50558516466; both copies have SHA256
`23d477aefcf4fdf1debf671436baefd29f4c422ed06523771cef59902d074be2`.
This identifies a client compatibility problem; it does not establish a personal
or GitHub-account ban, a lifetime quota, or when the site's settings changed.
Cloudflare documents this client configuration at
https://developers.cloudflare.com/waf/tools/browser-integrity-check/.

Explicit matching-only requests can reference a frozen R2 queue with
`call_selection_key`, `call_selection_sha256` and `target_calls`. The digest binds
the target call IDs, talkgroups and epochs. Preparation resolves those IDs against
the frozen source metadata keys, verifies dates and displayed durations, and
rejects missing or changed calls before any workers start. Complete drafts are
excluded from this queue. Neighboring nonmatching calls are excluded from the
input, including the context pass; the context pass can use preceding selected
calls only. Selected snapshots are labeled incomplete, preserving full source
manifests and coverage information. The current request targets 11,229 matching
calls with up to 20 workers and keeps all output in `utah-county-radio`.

## Explicitly approved reconciliation snapshots

The cloud workflow continues to keep its raw output in R2. Separately, the user
approved reconciling completed county passes and committing those review results,
including sensitive transcript content, to staging on December 19. The first
snapshot contains 1,934 completed records across 21 talkgroups and 36
talkgroup/date combinations. Its review files are under
`records-pending-review/utah-county-reconciliations/2026-12-19/`, with counts and
provenance in `findings/utah-county-reconciliation-2026-12-19.json`.

These are conservative text reconciliations, not human audio verification.
Raw passes remain attached to each record, disagreements are bracketed, and
uncertain text is marked for listening review. Source audio and resumable worker
checkpoints remain in R2. This separate staging snapshot does not add calls to
the website, modify D1, or change the running workflow.
