#!/usr/bin/env python3
"""Isolated paired original-WAV/M4A experiment; never updates public archives."""
import argparse
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time
from datetime import datetime, timezone
import boto3
from faster_whisper import WhisperModel

BUCKET = 'utah-county-radio'
ROOT = 'transcription-runs/law2-wav-vs-m4a-dec24-2026-v1'
SIGNATURE = '3906253b04d3c268a711cc65c94a797cbaa52dac418217965a4ce21b8f390813'
MANIFEST = f'dcfems/5922/2026-12-24/reconciled/{SIGNATURE}/calls.json'
REVISION = 'd1d751a5f8271d482d14ca55d9e2deeebbae577f'
KINDS = ('original', 'filtered', 'context')

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--part', type=int, choices=range(4), required=True)
    args = p.parse_args()
    s3 = boto3.client('s3', endpoint_url=os.environ['UTAH_COUNTY_R2_ENDPOINT'],
                      aws_access_key_id=os.environ['UTAH_COUNTY_R2_ACCESS_KEY_ID'],
                      aws_secret_access_key=os.environ['UTAH_COUNTY_R2_SECRET_ACCESS_KEY'])
    def read(key):
        return json.loads(s3.get_object(Bucket=BUCKET, Key=key)['Body'].read())
    def save(key, value):
        s3.put_object(Bucket=BUCKET, Key=ROOT+'/'+key,
                      Body=(json.dumps(value, ensure_ascii=False, indent=2)+'\n').encode(),
                      ContentType='application/json', CacheControl='no-cache')
    cfg = json.loads(Path('scripts/radio-transcription-settings.json').read_text())
    assert importlib.metadata.version('faster-whisper') == '1.2.1'
    assert importlib.metadata.version('ctranslate2') == '4.8.3'
    assert importlib.metadata.version('av') == '16.0.1'
    data = read(MANIFEST)
    assert data['date'] == '2026-12-24' and data['talkgroup'] == 5922 and len(data['calls']) == 80
    assert len({c['id'] for c in data['calls']}) == 80
    first, last = args.part*20, (args.part+1)*20
    started = time.monotonic()
    status = dict(part=args.part, start=first, end=last, state='running', completed=0,
                  target=20, formats=['wav','m4a'], passes_per_format=3,
                  source_manifest=MANIFEST, model_revision=REVISION, settings=cfg,
                  comparison_method='Identical fixed baseline prompts and token limits for each paired pass.',
                  engine_versions={k:importlib.metadata.version(k) for k in ('faster-whisper','ctranslate2','av')})
    save(f'shards/{args.part}.json', status)
    model = WhisperModel(cfg['model'], device='cpu', compute_type='int8', cpu_threads=cfg['cpu_threads'],
                         download_root=os.environ['RUNNER_TEMP']+'/county-radio-models', revision=REVISION)
    for i in range(first, last):
        call = data['calls'][i]
        baseline = read(call['source_checkpoint']['key'])
        assert baseline['call_id'] == call['id'] and set(baseline['passes']) == set(KINDS)
        record = dict(index=i+1, id=call['id'], epoch=call['epoch'], radio_ids=call['radio_ids'],
                      source_checkpoint=call['source_checkpoint'], original_reconciled_transcript=call['transcript'],
                      original_baseline_passes=baseline['passes'], formats={}, human_validated=False)
        with tempfile.TemporaryDirectory(prefix='paired-law2-') as temp:
            for fmt in ('wav','m4a'):
                storage = call['wav_storage'] if fmt == 'wav' else call['audio_storage']
                assert storage['bucket'] == BUCKET and storage['verified'] is True
                raw = s3.get_object(Bucket=BUCKET, Key=storage['key'])['Body'].read()
                assert len(raw) == storage['size_bytes'] and hashlib.sha256(raw).hexdigest() == storage['sha256']
                source = Path(temp)/('source.'+fmt)
                source.write_bytes(raw)
                result = dict(audio=storage, passes={})
                record['formats'][fmt] = result
                for kind in KINDS:
                    prior = baseline['passes'][kind]
                    current = source
                    if kind == 'filtered':
                        current = Path(temp)/('filtered-'+fmt+'.wav')
                        subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(source),'-af',cfg['filter'],
                                        '-ar',str(cfg['sample_rate']),'-ac','1',str(current)],check=True,timeout=90)
                    segments, info = model.transcribe(str(current), language=cfg['language'], beam_size=cfg['beam_size'],
                        temperature=cfg['temperature'], condition_on_previous_text=cfg['condition_on_previous_text'],
                        vad_filter=cfg['vad_filter'], initial_prompt=prior['prompt'], max_new_tokens=prior['token_limit'])
                    segments = list(segments)
                    tokens = sum(len(s.tokens) for s in segments)
                    result['passes'][kind] = dict(text=' '.join(s.text.strip() for s in segments).strip(),
                        prompt=prior['prompt'], token_limit=prior['token_limit'], token_count=tokens,
                        token_cap_reached=tokens >= prior['token_limit'], duration_seconds=info.duration,
                        segments=[dict(start=s.start,end=s.end,text=s.text,avg_logprob=s.avg_logprob,
                                       no_speech_prob=s.no_speech_prob,compression_ratio=s.compression_ratio) for s in segments])
                    save(f'calls/{i+1:03d}.json',record)
                    print(f'Clip {i+1}/80 {fmt} {kind} saved',flush=True)
        status['completed'] += 1
        status['updated_at'] = datetime.now(timezone.utc).isoformat()
        save(f'shards/{args.part}.json',status)
    status.update(state='complete',elapsed_seconds=time.monotonic()-started)
    save(f'shards/{args.part}.json',status)

if __name__ == '__main__':
    main()
