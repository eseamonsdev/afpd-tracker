#!/usr/bin/env python3
"""Verify one metadata-specified audio download. No retries, collection or ASR."""
import hashlib
import json
import os
from pathlib import Path
import urllib.error
import utah_county_openmhz as archive


def main():
    call = json.loads(Path('data/collection-requests/openmhz-audio-probe.json').read_text())
    result = {'call_id': call['call_id'], 'media_url': call['media_url'],
              'user_agent': archive.AUDIO_USER_AGENT, 'runner': os.environ.get('RUNNER_ENVIRONMENT', 'local'),
              'run_id': os.environ.get('GITHUB_RUN_ID'), 'valid_audio': False}
    try:
        audio, duration = archive.fetch_audio(call, call['talkgroup'])
        digest = hashlib.sha256(audio).hexdigest()
        if digest != call['expected_sha256']:
            raise ValueError('Audio checksum differs from independently validated sample')
        result.update(status=200, valid_audio=True, duration_seconds=duration,
                      bytes=len(audio), sha256=digest)
    except urllib.error.HTTPError as exc:
        result.update(status=exc.code, cf_ray=exc.headers.get('CF-Ray'),
                      error_body=exc.read(2048).decode(errors='replace'))
    except Exception as exc:
        result['error'] = str(exc)
    Path('openmhz-audio-probe-result.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result), flush=True)
    if not result['valid_audio']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
