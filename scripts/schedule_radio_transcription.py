#!/usr/bin/env python3
"""Plan untouched, downloaded radio days; never download or publish transcripts."""
import argparse
import hashlib
import json
import os
from pathlib import Path

import transcribe_radio_batches as batches
from transcribe_afpd_radio import read

ROOT = Path(__file__).resolve().parents[1]


def plan(root=ROOT, day=None, talkgroup=None):
    cfg = read(root / 'scripts/radio-transcription-settings.json')
    signature = hashlib.sha256((root / 'scripts/radio-transcription-settings.json').read_bytes()).hexdigest()
    jobs = []
    for path in sorted((root / 'public/records/openmhz').glob('*/calls.json')):
        data = read(path)
        group, date = data.get('talkgroup'), data.get('date')
        if group not in (6001, 5922) or not date:
            continue
        if (day and date != day) or (talkgroup and group != talkgroup):
            continue
        calls = data['calls']
        # One published clip disqualifies the entire day, including verified silence.
        if any(c.get('validated') is True or
               any(isinstance(c.get(k), str) and c[k].strip()
                   for k in ('transcript', 'original_transcript')) for c in calls):
            continue
        selection = 'afpd_missing' if group == 5922 else 'missing'
        directory = root / 'transcription-work' / str(group) / date
        clips = batches.restore(directory, data, signature)
        targets = batches.selected_indices(data, selection)
        ready, _ = batches.available_targets(path.parent.name, data, targets, cfg, clips)
        if any(not batches.completed(clips.get(calls[i]['original_filename'], {})) for i in ready):
            jobs.append({'day': date, 'talkgroup': str(group), 'selection': selection})
    return jobs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day')
    parser.add_argument('--talkgroup', type=int, choices=(6001, 5922))
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    jobs = plan(day=args.day, talkgroup=args.talkgroup)
    if args.check:
        # Recheck the current checkout after waiting for the per-day runner lock.
        return 0 if jobs else 3
    if len(jobs) > 256:
        raise ValueError('More than 256 eligible days; narrow the manual date/talkgroup filters')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write('matrix=' + json.dumps({'include': jobs}, separators=(',', ':')) + '\n')
            output.write('has_work=' + str(bool(jobs)).lower() + '\n')
    print(json.dumps(jobs, indent=2))
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
            summary.write(f'Queued {len(jobs)} untouched talkgroup/day transcription jobs. Reconciliation remains separate.\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
