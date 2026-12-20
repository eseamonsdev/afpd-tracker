#!/usr/bin/env python3
"""Assign the explicitly requested reviewer without changing review history."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
REQUEST = ROOT / 'records-pending-review/radio-reviewer-request.json'


def attributions(value, path=''):
    if isinstance(value, dict):
        for key, child in value.items():
            field = f'{path}.{key}' if path else key
            normalized = re.sub('[^a-z]', '', key.lower())
            if field != 'reviewer' and child not in (None, '', False, [], {}) and (
                normalized in {'reviewer', 'reviewername', 'validatedby', 'verifiedby',
                               'reviewedby', 'checkedby', 'approvedby', 'editedby',
                               'validator', 'verifier', 'editor'} or
                re.search(r'(review|validat|verif).*(by|name)$', normalized)
            ):
                yield field, child
            yield from attributions(child, field)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from attributions(child, f'{path}[{index}]')


def assign(root=ROOT, request=None):
    root = Path(root)
    request = request or json.loads(REQUEST.read_text())
    reviewer = request['reviewer']
    if reviewer != 'Eric Seamons':
        raise ValueError('This assignment requires the exact approved reviewer name')
    prepared, targets, flags = [], [], []
    changed = 0
    for file in sorted((root / 'public/records/openmhz').glob('*/calls.json')):
        raw = file.read_text(encoding='utf-8')
        data = json.loads(raw)
        modified = False
        for number, call in enumerate(data['calls'], 1):
            alternate = list(attributions(call))
            if alternate:
                flags.append({'archive': file.relative_to(root).as_posix(),
                              'talkgroup': data['talkgroup'], 'date': data['date'],
                              'clip_number': number, 'call_id': call['id'],
                              'validated': call.get('validated') is True,
                              'alternate_fields': [{'field': k, 'value': v} for k, v in alternate]})
            if call.get('validated') is True:
                targets.append(call['id'])
                if call.get('reviewer') != reviewer:
                    call['reviewer'] = reviewer
                    modified = True
                    changed += 1
        if modified:
            match = re.search(r'\n( +)"', raw)
            indent = len(match.group(1)) if match else 2
            prepared.append((file, json.dumps(data, ensure_ascii=False, indent=indent)+'\n'))
    if len(set(targets)) != len(targets):
        raise ValueError('Duplicate verified call IDs')
    digest = hashlib.sha256('\n'.join(sorted(targets)).encode()).hexdigest()
    if len(targets) != request['verified_count'] or digest != request['verified_ids_sha256']:
        raise ValueError('Verified call selection changed; review before assigning names')
    # All selections are validated before any archive is written.
    for file, content in prepared:
        file.write_text(content, encoding='utf-8')
    report = root / 'records-pending-review/radio-reviewer-attribution'
    report.mkdir(parents=True, exist_ok=True)
    (report / 'alternate-fields.json').write_text(json.dumps({
        'reviewer': reviewer, 'verified_count': len(targets),
        'verified_ids_sha256': digest, 'flagged_calls': len(flags),
        'note': 'Alternate attribution fields are preserved as historical metadata; no transcript or verification status was changed.',
        'calls': flags}, ensure_ascii=False, indent=2)+'\n')
    with (report / 'alternate-fields.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['talkgroup', 'date', 'clip_number', 'call_id', 'validated', 'field', 'existing_value', 'reviewer', 'archive'])
        for flag in flags:
            for item in flag['alternate_fields']:
                writer.writerow([flag['talkgroup'], flag['date'], flag['clip_number'], flag['call_id'], flag['validated'], item['field'], json.dumps(item['value'], ensure_ascii=False), reviewer if flag['validated'] else '', flag['archive']])
    result = {'verified': len(targets), 'updated': changed, 'archives_updated': len(prepared), 'flagged_calls': len(flags)}
    print(json.dumps(result))
    return result


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__).parse_args()
    assign()
