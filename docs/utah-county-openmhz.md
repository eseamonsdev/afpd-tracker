# Manual Utah County OpenMHz archive

Workflow: `collection-utah-county-openmhz-pi.yml` / **Collect Utah County OpenMHz on Pi**.
It has only `workflow_dispatch`: no cron, push trigger, or automatic chaining
from the AFPD pipeline. No run is started by adding this workflow.

Enter any Utah County talkgroup's numeric OpenMHz ID (1-65535), including
unidentified groups. Supply one talkgroup and one finished America/Denver date
per run. The source remains the `dcfems` OpenMHz system; entering an ID does not
establish its agency or whether this contributor recorded it. The existing
Lone Peak (6012) and Pleasant Grove (6018) labels are preserved. Other groups
use an unidentified talkgroup label rather than guessing an agency.

## Settings

The destination is fixed to **utah-county-radio**, separate from afpd-public-media.
Create these repository secrets using R2 S3 credentials with Object Read & Write
access to the new bucket:

- `UTAH_COUNTY_R2_ACCESS_KEY_ID`
- `UTAH_COUNTY_R2_SECRET_ACCESS_KEY`

Set the repository variable `UTAH_COUNTY_R2_ENDPOINT` to the account's HTTPS R2
S3 endpoint. If absent, the workflow uses the existing `R2_ENDPOINT` variable;
the two buckets in the same account use the same endpoint. Existing AFPD
credentials, bucket configuration, Worker, and workflows are not modified.

The Pi runner needs its existing `self-hosted`, `Linux`, `ARM64`, `openmhz`
labels and Chromium running on localhost port 9222, as with the AFPD collector.
Collection uses its existing browser session. Audio downloads run on a hosted
GitHub runner, releasing the Pi after metadata publication.

## Manual use

Choose **Run workflow**, enter `day` and the numeric `talkgroup`, and choose:

- `collect-and-download`: collect and validate both source date boundaries,
  publish `calls.json`, then download the audio.
- `download-only`: resume from `calls.json` already in the bucket, without
  recollecting metadata or using the Pi browser.

`collect_only` is a boolean checkbox, default **false**. When checked (`true`),
it overrides either mode: collect and save validated metadata, then skip the
entire audio-download job. The browser collector blocks audio requests, so no
source audio is downloaded in this mode. Metadata retains timestamps, talkgroup
IDs, source radio IDs, durations, and audio URLs for later comparison. Existing
download progress is preserved when recollecting a previously saved day.

For example, `day=2026-12-08`, `talkgroup=6002`, `collect_only=true` collects
that day's metadata only. To download it later, uncheck `collect_only` and
select `download-only`. This is one talkgroup/day per run, not an automatic
enumeration of all county groups or a date-range scan.

A quiet or absent group may fail to cross both source date boundaries; the
collector then reports incomplete coverage rather than publishing an empty
day as complete. Successful collection only covers calls exposed by OpenMHz,
not every transmission or encrypted/unrecorded activity.

The new workflow shares the existing Pi browser and source-download concurrency
locks to avoid simultaneous browser use or overlapping source downloads. Its
own workflow lock serializes updates to the new archive's index. A manual run
can therefore wait for an existing AFPD job; it does not cancel that job.

## Bucket layout

| Object | Purpose |
| --- | --- |
| `dcfems/6018/2026-12-03/calls.json` | All collected calls and per-call download status |
| `dcfems/6018/2026-12-03/dcfems-6018-<epoch>.m4a` | Validated source audio |
| `index.json` | Agency, channel, date, and progress counts for discovering daily metadata |

Only code and configuration live in GitHub. No collected metadata, audio,
browser output, or recovery artifacts are uploaded to GitHub or committed.
Temporary collection output is cleaned from the Pi. The workflow does not
transcribe, reconcile, update D1, build the website, or deploy a Worker.

## Integrity and retries

Audio is checked with ffprobe and matched to its source duration, uploaded
without overwriting existing objects, then read back and checked with SHA-256.
Existing saved objects are also verified on reruns. Recollecting a day preserves
download and transcript fields; a collection that would remove existing calls
is rejected. JSON updates use conditional writes to avoid lost updates.

`calls.json` is checkpointed every 25 calls and on normal errors; a hard runner
termination can leave up to 25 uploaded clips without updated metadata. Reruns
verify and recover those existing objects. Failed downloads remain recorded and
make the run fail visibly; HTTP 429 stops downloading immediately. Run
`download-only` later to retry. Index counts are refreshed at metadata
publication and at the end of audio processing.

Public access is controlled by the bucket's Cloudflare configuration. This
workflow does not change the bucket's audience or configure a public domain.


### Discovery search timeouts

The candidate batch runner passes `--first-call-timeout-ms=10000` and
`--pagination-timeout-ms=15000`. The first limit is one shared 10-second deadline
for the initial call-list response and first visible call row, after navigation.
Pagination stops after 15 seconds without an additional call. Navigation and
manual verification retain their existing limits. Timeout observations remain
incomplete and their partial metadata is retained for follow-up; they are never
published as verified empty days. The regular collector, without these flags,
retains its 45-second initial-response wait, 15-second first-row wait and
45-second pagination wait.
