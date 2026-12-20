#!/usr/bin/env python3
"""Consolidate duplicate call attribution into reviewer, preserving review history."""
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def canonical_name(value):
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        raise ValueError('Reviewer attribution must be text')
    name = value.strip()
    return 'Eric Seamons' if name.rstrip('.') in {'Eric', 'Eric Seamons'} else name


def consolidate(root=ROOT, request=None):
    root = Path(root)
    request = request or json.loads((root / 'records-pending-review/radio-reviewer-request.json').read_text())
    prepared, targets, removed = [], [], []
    for file in sorted((root / 'public/records/openmhz').glob('*/calls.json')):
        raw = file.read_text(encoding='utf-8')
        data = json.loads(raw)
        modified = False
        for call in data['calls']:
            if call.get('validated') is True:
                targets.append(call['id'])
            review = call.get('transcript_review')
            aliases = {}
            if 'validated_by' in call:
                aliases['validated_by'] = call['validated_by']
            if isinstance(review, dict) and 'reviewer' in review:
                aliases['transcript_review.reviewer'] = review['reviewer']
            if not aliases:
                continue
            names = {canonical_name(v) for v in [call.get('reviewer'), *aliases.values()]}
            names.discard(None)
            if len(names) > 1:
                raise ValueError(f'Conflicting reviewer attribution for {call["id"]}; no files were written')
            if names:
                call['reviewer'] = names.pop()
            call.pop('validated_by', None)
            if isinstance(review, dict):
                review.pop('reviewer', None)
            removed.append({'archive': file.relative_to(root).as_posix(), 'call_id': call['id'],
                            'reviewer': call.get('reviewer'), 'removed_fields': aliases})
            modified = True
        if modified:
            match = re.search(r'\n( +)"', raw)
            prepared.append((file, json.dumps(data, ensure_ascii=False, indent=len(match.group(1)) if match else 2)+'\n'))
    digest = hashlib.sha256('\n'.join(sorted(targets)).encode()).hexdigest()
    if len(targets) != len(set(targets)) or len(targets) != request['verified_count'] or digest != request['verified_ids_sha256']:
        raise ValueError('Verified call selection changed; no files were written')
    for file, content in prepared:
        file.write_text(content, encoding='utf-8')
    result = {'verified_calls': len(targets), 'calls_consolidated': len(removed),
              'archives_updated': len(prepared), 'removed_field_count': sum(len(c['removed_fields']) for c in removed)}
    report = root / 'records-pending-review/radio-reviewer-attribution/consolidation.json'
    if removed:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({**result, 'note': 'Only duplicate attribution names were removed. Transcripts, verification flags, timestamps, previous text and other provenance remain unchanged.', 'calls': removed}, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(result))
    return result


if __name__ == '__main__':
    consolidate()
