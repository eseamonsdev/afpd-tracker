#!/usr/bin/env python3
"""One priority day/group, using the existing three-pass engines and checkpoints."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

from radio_config import TALKGROUPS, valid_day

REQUEST = Path('data/collection-requests/utah-county-transcription.json')


def inputs(env):
    day = valid_day(env.get('DAY', ''))
    if day > datetime.now(ZoneInfo('America/Denver')).date().isoformat():
        raise ValueError('Choose a current or past Mountain date')
    group = env.get('TALKGROUP', '')
    if not re.fullmatch(r'[1-9]\d{0,4}', group) or int(group) > 65535:
        raise ValueError('Talkgroup must be an integer from 1 to 65535')
    group = int(group)
    backend = env.get('PRIORITY_ARCHIVE', 'auto')
    if backend == 'auto':
        backend = 'project' if group in TALKGROUPS else 'county'
    if backend not in ('project', 'county'):
        raise ValueError('Archive must be auto, project or county')
    if backend == 'project' and group not in TALKGROUPS:
        raise ValueError('Project archive supports 6001, 5922 and 6036; use county for other groups')
    selection = env.get('SELECTION', 'missing')
    if selection not in ('missing', 'all', 'afpd_missing', 'dispatch_missing'):
        raise ValueError('Unsupported transcription selection')
    if selection in ('afpd_missing', 'dispatch_missing') and (backend != 'project' or group != 5922):
        raise ValueError('AFPD/dispatch selections require project Law 2')
    return day, group, backend, selection


def prepare(env):
    day, group, backend, selection = inputs(env)
    if backend == 'county':
        run_id = env.get('GITHUB_RUN_ID', 'local')
        attempt = env.get('GITHUB_RUN_ATTEMPT', '1')
        if not re.fullmatch(r'(?:\d+|local)', run_id) or not re.fullmatch(r'\d+', attempt):
            raise ValueError('Invalid workflow run identity')
        request = dict(id=f'priority-{group}-{day}-{run_id}-{attempt}',
                       dates=[day], talkgroups=[group], saved_audio_only=True,
                       one_runner_per_day=True, canonical_audio_verified=True)
        REQUEST.parent.mkdir(parents=True, exist_ok=True)
        REQUEST.write_text(json.dumps(request, indent=2) + '\n')
    if env.get('GITHUB_OUTPUT'):
        with open(env['GITHUB_OUTPUT'], 'a') as output:
            output.write(f'archive={backend}\n')
    print(f'Priority {day} / {group}: {backend} archive; three passes, one job. Reconciliation remains separate.')
    return day, group, backend, selection


def county_context(env):
    import utah_county_transcribe as county
    day, group, backend, _ = inputs(env)
    if backend != 'county':
        raise ValueError('County context requires county archive')
    request = json.loads(REQUEST.read_text())
    if (request.get('dates') != [day] or request.get('talkgroups') != [group]
            or request.get('saved_audio_only') is not True
            or request.get('one_runner_per_day') is not True
            or request.get('canonical_audio_verified') is not True
            or not re.fullmatch(r'priority-[a-z0-9-]{1,70}', request.get('id', ''))):
        raise ValueError('Priority request identity or saved-audio scope changed')
    client = county.archive.client()
    client.head_bucket(Bucket=county.archive.BUCKET)
    return county, client, 'transcription-runs/' + request['id']


def run(env, model_dir):
    day, group, backend, selection = inputs(env)
    if backend == 'project':
        subprocess.run([sys.executable, '-u', 'scripts/transcribe_radio_batches.py',
                        '--date', day, '--talkgroup', str(group), '--target-branch', 'staging',
                        '--selection', selection, '--batch-size', '200',
                        '--audio-dir', str(Path(env['RUNNER_TEMP']) / 'radio-audio-priority'),
                        '--model-dir', model_dir], check=True)
        return
    county, client, root = county_context(env)
    plan = county.prepare(client, root)
    jobs = plan['jobs']
    if not jobs:
        raise ValueError('No saved audio for the selected county day/talkgroup')
    if len(jobs) != 1 or (jobs[0]['date'], jobs[0]['talkgroup'], jobs[0]['part']) != (day, group, 0):
        raise ValueError('Priority plan must contain exactly the selected day/talkgroup')
    county.worker(client, root, 0, model_dir)


def report(env):
    day, group, backend, _ = inputs(env)
    if backend == 'county':
        county, client, root = county_context(env)
        plan, _ = county.archive.read_json(client, root + '/plan.json')
        if plan is None:
            message = 'No county plan saved; inspect the failed step.'
        else:
            return county.report(client, root)
    else:
        path = Path('transcription-work') / str(group) / day / 'status.json'
        if path.exists():
            data = json.loads(path.read_text())
            if (data.get('date'), data.get('talkgroup')) != (day, group):
                raise ValueError('Progress checkpoint identity differs from priority request')
            message = (f"{day} talkgroup {group}: {data['three_pass_clips']}/{data['total_clips']} "
                       f"clips saved; {data['state']}. Reconciliation remains separate.")
        else:
            message = 'No project checkpoint yet; inspect the failed step.'
    print(message)
    if env.get('GITHUB_STEP_SUMMARY'):
        with open(env['GITHUB_STEP_SUMMARY'], 'a') as summary:
            summary.write(message + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'run', 'report'))
    parser.add_argument('--model-dir', default=os.environ.get('RUNNER_TEMP', '/tmp') + '/radio-models')
    args = parser.parse_args()
    if args.mode == 'prepare':
        prepare(os.environ)
    elif args.mode == 'run':
        run(os.environ, args.model_dir)
    else:
        report(os.environ)


if __name__ == '__main__':
    main()
