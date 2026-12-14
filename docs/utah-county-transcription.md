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
