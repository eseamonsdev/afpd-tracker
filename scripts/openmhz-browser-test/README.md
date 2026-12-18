# OpenMHz scrolling metadata collector

Requires Node.js 20+ and Playwright. On a Raspberry Pi, use a supported 64-bit OS. From this directory, install the script dependencies:

```sh
npm ci
```

Start Chromium from a terminal on the Pi's desktop and keep it running:

```sh
chromium --remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 \
  --user-data-dir="$HOME/.config/chromium-openmhz" \
  "https://openmhz.com/system/dcfems?filter-type=talkgroup&filter-code=6001"
```

In a second terminal, run the collector:

```sh
node collect-openmhz.cjs --date=2026-11-03 --talkgroup=6001
```

By default it connects to `http://127.0.0.1:9222`, reuses the existing browser profile and cookies, and opens its own collection tab. On success or failure it closes its collection tab and disconnects, leaving Chromium and your other tabs open. For a manual debugging run, add `--keep-failed-tab` to leave that run's tab open only if it fails. Scheduled runs should omit this flag so repeated failures do not accumulate tabs. Routing and audio blocking apply only to the collection tab. The browser retains its existing timezone and settings; date boundaries and progress labels still use `--timezone` (America/Denver by default). Complete any browser verification manually when prompted; attached mode does not require `--headed`.

Use `--cdp-url=http://127.0.0.1:OTHER_PORT` to change the connection. A failed connection stops with instructions; it never silently launches a fresh browser.

To explicitly use the previous separate-browser behavior, add `--launch-browser`. Only that mode needs Playwright's downloaded Chromium (`npx playwright install --with-deps chromium`), or `--executable-path=/usr/bin/chromium` for a compatible installed browser. `--proxy` and `--ignore-https-errors` also require `--launch-browser`; attached mode uses the browser's existing settings. Do not combine `--launch-browser` with `--cdp-url`.

Collect multiple days sequentially:

```sh
node collect-openmhz.cjs --from=2026-10-27 --to=2026-10-29 --talkgroup=6001 --buffer-ms=500
```

The default timezone is America/Denver; midnight boundaries account for daylight saving time. Default system: dcfems. Other options: `--system=...`, `--timezone=...`, `--output=...`, `--headed`, `--max-requests=500`, `--max-scrolls=500`.

The browser opens the normal filtered page at the midpoint of the requested window and scrolls in both directions. It records the page's own JSON responses and retains every call field, including srcList radio IDs. Metadata requests are serialized with a 500 ms buffer after each response finishes. No audio is downloaded. Each full day produces calls.json, browser-batches.json (full responses for auditing), and summary.json under openmhz-results/YYYY-MM-DD/.

## Half days and custom hours

The main **Collect OpenMHz — all or one talkgroup** workflow (`collection-utah-county-openmhz-pi.yml`) supports all combinations below:

| Input | Choices |
| --- | --- |
| Scope | One talkgroup (1–65535) or every talkgroup, including patches and unidentified groups |
| Window | Full day, midnight–noon, noon–midnight, or optional start/end hours within the selected window |
| Mode | Metadata only, collect metadata and download audio, or resume audio downloads from saved metadata |

The existing `collect_only` checkbox remains compatible and overrides the mode to metadata only. Single-group full-day archives and the older download-only path remain supported. The older AFPD Git-based workflow and the all-talkgroup investigation workflow also remain available.

The main workflow checkpoints browser results in R2 every 30 seconds. After both requested boundaries are verified it publishes per-talkgroup metadata plus a manifest for the chosen scope/date/hours. Partial windows have their own metadata paths and index rows; completing one cannot mark a full day complete. All-group audio mode downloads every collected call, including calls without watchlist matches. Audio retains the existing URL, duration, checksum and stored-object verification. Rerun `download-only` with the same scope/date/hours to resume after an interruption; verified files are checked and skipped. Audio downloads run separately from the Pi collection and retain the hosted runner's six-hour timeout.

Equivalent commands from the repository root:

```sh
python3 scripts/utah_county_collect.py --mode metadata-only --date 2026-12-08 --scope all-talkgroups --window second-half --start-hour 18
python3 scripts/utah_county_collect.py --mode collect-and-download --date 2026-12-08 --scope single-talkgroup --talkgroup 6001
python3 scripts/utah_county_collect.py --mode download-only --date 2026-12-08 --scope single-talkgroup --talkgroup 6001 --start-hour 8 --end-hour 11
```

Full-day collection remains the default. All hours below are local to `--timezone` (America/Denver by default). Start is inclusive; end is exclusive. Hour 24 is the following midnight.

```sh
node collect-openmhz.cjs --date=2026-12-08 --all-talkgroups --window=first-half
node collect-openmhz.cjs --date=2026-12-08 --all-talkgroups --window=second-half
node collect-openmhz.cjs --date=2026-12-08 --all-talkgroups --window=second-half --start-hour=18
node collect-openmhz.cjs --date=2026-12-08 --all-talkgroups --start-hour=8 --end-hour=11
```

`first-half` means 00:00–12:00; `second-half` means 12:00–24:00. Optional start/end hours must stay within the selected half. Without a half selected, any increasing whole-hour range within 0–24 is allowed. The page opens inside that slice and pagination checks its two boundaries. Summaries and snapshots include `collectionWindow`; a complete slice does not establish complete daily coverage. Partial output is isolated under `YYYY-MM-DD/hours-HH-HH/`, so it cannot overwrite the full-day folder. Adjacent slices do not double-count their shared boundary. On a fall-back day a repeated hour starts at its first occurrence; nonexistent spring-forward hours are rejected.

The unfiltered GitHub workflow offers `date`, `window`, `start_hour`, and `end_hour` manual inputs, with the same Mountain-time rules. Push-triggered requests can set these fields in `data/collection-requests/utah-county-unfiltered-dec9.json` (hours use underscore names). Blank manual date uses the saved request's date. Manual full-day is the default; custom hours are optional. The wrapper validates inputs before starting storage or Chromium.

Partial R2 runs are stored under `investigations/<request-id>/windows/HH-HH/runs/<run-id>-<attempt>/`, with their own latest-run pointer; full-day storage is unchanged. Status includes `collection_window`, `coverage` for that requested window, and `full_day_coverage`. Separate slices are not automatically merged: union by call ID and verify combined interval coverage before reporting a full-day total. The collector has a six-hour execution allowance within a seven-hour workflow.

A complete result requires observing calls before the requested start and at or after the requested end (both midnights for a full day). A stalled page, HTTP error, request failure, or request/scroll cap produces an incomplete result and a nonzero exit code, while retaining collected records. This conservative check may report incomplete for an empty window or a long silence extending past a boundary. Completeness means traversing the feed's pagination across the requested interval; it cannot establish that the feed recorded every radio transmission.

Checkpointed output preserves work for inspection; rerunning currently recollects the date rather than resuming browser pagination. Do not run overlapping collectors against the same output directory.

Advanced environment options: `--proxy=http://host:port`. `--ignore-https-errors` is available only for environments with a known intercepting test proxy; leave it off for ordinary Pi use.

## Progress output

Logs work the same in a terminal and GitHub Actions (plain, append-only lines). A start line identifies the date, talkgroup, timezone and buffer. Direction changes and midnight boundaries are logged immediately. Every 10 seconds, a heartbeat shows:

- Current phase (loading or scrolling older/newer).
- Timestamps of the top and bottom visible call rows, in America/Denver by default, labeled MDT/MST as appropriate.
- Unique calls collected within the requested day and metadata requests sent.
- Seconds since the last response, plus a waiting notice after 20 seconds without new calls.
- Oldest and newest timestamps captured across all batches (including the boundary calls outside the day).

A final compact line reports COMPLETE or INCOMPLETE, count, requests, boundary checks and the output directory. Detailed JSON remains in summary.json rather than filling the console. There is no per-request or per-row console dump. Adjust the heartbeat with `--progress-seconds=10` (minimum 1).

## Sequential audit of additional Utah County groups

This collector accepts any valid P25 talkgroup ID; the group must actually be
carried by the selected feed. To audit the eleven previously screened groups:

```sh
npm run audit -- --dates=2026-10-22,2026-10-29 \
  --known-ids=../../public/records/openmhz/afpd-radio-ids.json \
  --output=../../openmhz-audit-results
```

Override the list with `--talkgroups=6002,6223,6224`. Jobs run sequentially and
write separate OUTPUT/TALKGROUP/DATE directories. `audit.json` counts matching
calls and distinct matching radio IDs and retains the exact call IDs. Every
source entry is compared, including secondary sources; zero/negative placeholders
are excluded. IDs observed on AFPD channels do not prove AFPD ownership.
Incomplete jobs are explicitly marked and cannot establish a full-day negative.
An environment/access failure stops the remaining jobs. The audit runner accepts
`--buffer-ms`, `--progress-seconds`, `--executable-path`, `--proxy`, `--cdp-url` and `--launch-browser` too.

Run `npm test` for browser attachment/cleanup, date/DST, invalid-calendar and multi-source exact-match tests.
The collector and audit runner do not modify site archives or trigger audio jobs.

## Diagnosing a failed run

Each run writes `network-diagnostics.json` with failed call-list request URLs, methods, browser errors, HTTP error status and selected response headers, plus browser console errors and warnings. A generic `net::ERR_FAILED` alone does not identify the cause; inspect these saved events. To inspect a failed page live, explicitly rerun with `--keep-failed-tab`; close that debugging tab when finished.

Old `navigation-error-*` files and `network-diagnostics.json` are cleared at startup so a previous challenge page cannot be mistaken for evidence from the new run. Navigation diagnostics are created only if navigation itself fails. Timestamps in all diagnostics identify the attempt they belong to.
