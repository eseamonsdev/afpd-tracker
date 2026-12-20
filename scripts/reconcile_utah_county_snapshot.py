"""Conservative text reconciliation of a frozen county three-pass snapshot.

This does not listen to audio, verify speakers, or publish to the website.
Usage: python scripts/reconcile_utah_county_snapshot.py --input snapshot.json
"""
import argparse
import collections
import difflib
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KINDS = ('original', 'filtered', 'context')
METHOD = ('Conservative text reconciliation of original, filtered and context ASR; '
          'all candidate wording read chronologically within each talkgroup. '
          'Differences remain bracketed unless explicitly adjudicated; raw passes and '
          'audio identity are retained. No direct audio listening or human verification. '
          'Agreement between passes is not independent confirmation of accuracy.')


def norm(text):
    return re.sub(r'[^a-z0-9]', '', text.lower())


def tokens(text):
    return re.findall(r"[\w]+(?:['’][\w]+)*|[^\w\s]", text)


def join(parts):
    text = ' '.join(parts)
    text = re.sub(r'\s+([,.!?;:])', r'\1', text)
    text = re.sub(r'\[\s+', '[', text)
    text = re.sub(r'\s+\]', ']', text)
    return text.strip()


def conservative_text(passes):
    texts = [passes[k]['text'].strip() for k in KINDS]
    if all(not t for t in texts):
        return '[Unclear; no speech text recovered by any pass.]', 'empty-passes'
    if len({norm(t) for t in texts}) == 1:
        return texts[0], 'three-pass-agreement'
    base = tokens(texts[0])
    if not base:
        return '[Unclear; original pass has no speech text.]', 'original-empty'
    # Use the original as an anchor, not as an authoritative winning pass.
    # Mark every change suggested by either other pass. Never silently vote.
    changes = []
    for text in texts[1:]:
        other = tokens(text)
        matcher = difflib.SequenceMatcher(None, [t.lower() for t in base],
                                         [t.lower() for t in other], autojunk=False)
        for tag, a, b, c, d in matcher.get_opcodes():
            if tag != 'equal' and norm(join(base[a:b])) != norm(join(other[c:d])):
                changes.append((a, b))
    if not changes:
        return texts[0], 'formatting-only'
    if len(base) <= 8 or sum(b-a for a,b in changes) > len(base)*.6:
        return '[Unclear; ASR candidates: '+ ' / '.join('“'+t+'”' for t in dict.fromkeys(texts) if t)+'.]', 'unresolved-short-or-divergent'
    intervals = []
    for a,b in sorted(changes):
        if intervals and a <= intervals[-1][1]:
            intervals[-1] = (intervals[-1][0], max(b,intervals[-1][1]))
        else:
            intervals.append((a,b))
    out = []; end = 0
    for a,b in intervals:
        out.extend(base[end:a])
        out.append('['+join(base[a:b])+'?]' if b>a else '[unclear]')
        end=b
    out.extend(base[end:])
    return join(out), 'bracketed-pass-disagreements'


def concerns(record):
    flags=[]
    for kind in KINDS:
        p=record['passes'][kind]
        if p.get('token_cap_reached'):
            flags.append(kind+':token-cap')
        if any(s.get('avg_logprob',0)<-1 or s.get('no_speech_prob',0)>.6 or s.get('compression_ratio',0)>2.4 for s in p.get('segments',[])):
            flags.append(kind+':low-confidence-or-repetition')
        text=p['text'].strip()
        if re.search(r'(.)\1{12,}|thanks? (?:you )?for watching|next video|please subscribe',text,re.I):
            flags.append(kind+':possible-hallucination')
        words=re.findall(r'\w+',text.lower())
        if len(words)>12 and len(set(words))/len(words)<.22:
            flags.append(kind+':repetitive-text')
    return flags


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--input',type=Path,required=True)
    ap.add_argument('--snapshot',type=Path,required=True)
    ap.add_argument('--decisions',type=Path,required=True)
    args=ap.parse_args()
    source=json.loads(args.input.read_text()); snapshot=json.loads(args.snapshot.read_text())
    decisions=json.loads(args.decisions.read_text())
    groups=collections.defaultdict(list); seen=set(); methods=collections.Counter(); review=0
    for ordinal,row in enumerate(source):
        key=row['key']; r=row['record']; parts=key.split('/')
        group=int(parts[1]); day=parts[2]; cid=r['call_id']; aid=r['audio']
        assert key in snapshot['keys'] and key.endswith('/'+cid+'.json')
        assert r['settings_sha256']==parts[4] and set(r['passes'])==set(KINDS)
        assert cid not in seen;seen.add(cid)
        assert aid['call_id']==cid and aid['epoch']==r['epoch'] and aid['bucket']=='utah-county-radio' and aid['verified'] is True
        assert aid['key']==f'dcfems/{group}/{day}/dcfems-{group}-{r["epoch"]}.m4a'
        assert re.fullmatch('[0-9a-f]{64}',aid['sha256']) and aid['size_bytes']>0
        assert datetime.fromtimestamp(r['epoch'],timezone.utc).astimezone(__import__('zoneinfo').ZoneInfo('America/Denver')).date().isoformat()==day
        text,method=conservative_text(r['passes']); flags=concerns(r)
        if cid in decisions:
            text=decisions[cid];method='editorial-text-decision'
        # Common one-word acknowledgement misrecognitions are possibilities,
        # never silently corrected to a verified dispatch response.
        elif all(norm(p['text']) in {'happy','coffee','cubby','papi','kapi','poppy'} for p in r['passes'].values()):
            text='[Copy?]';method='uncertain-dispatch-acknowledgement'
        elif all(norm(p['text']) in {'timefor','timeforit','temper','semper','thenfor','thenfour','emperor','standfor','tenfor','tenfour','10for','10four','10fourit','10fourt'} for p in r['passes'].values()):
            text='[10-4?]';method='uncertain-radio-acknowledgement'
        elif all(not p['text'].strip() or re.fullmatch(r'[AaHh!\s]+|You',p['text'].strip()) for p in r['passes'].values()):
            text='[Unclear; no reliable speech transcription.]';method='unreliable-vocalization'
        elif all(re.fullmatch(r'(?:[bB][eE]+[pP]|[bB][lL][eE]+[pP]|[tTdD][ -]?|[Ff]\*+|[.,!\s])+',p['text'].strip()) for p in r['passes'].values()):
            text='[Unclear; possible tone or vocalization.]';method='possible-tone'
        if flags and '[' not in text:
            text='['+text.rstrip('.')+'?]'
        needs_review=bool(flags or '[' in text)
        assert text.strip()
        methods[method]+=1;review+=needs_review
        entry={'id':cid,'epoch':r['epoch'],'timestamp_mountain':datetime.fromtimestamp(r['epoch'],timezone.utc).astimezone(__import__('zoneinfo').ZoneInfo('America/Denver')).isoformat(),
               'original_filename':aid['key'].split('/')[-1],'radio_ids':r['radio_ids'],
               'transcript':text,'original_transcript':text,'needs_review':needs_review,
               'validated':False,'human_validated':False,'audio_listening_verified':False,
               'reconciled':True,'reconciliation_method':method,'confidence_flags':flags,
               'source_checkpoint':{'bucket':'utah-county-radio','key':key},
               'settings_sha256':r['settings_sha256'],'audio':aid,'source_passes':r['passes']}
        groups[(group,day)].append(entry)
    dest=ROOT/'records-pending-review/utah-county-reconciliations/2026-12-19'
    dest.mkdir(parents=True,exist_ok=True)
    paths=[]
    for (group,day),calls in sorted(groups.items()):
        calls.sort(key=lambda c:(c['epoch'],c['id']))
        data={'schema_version':1,'system':'dcfems','talkgroup':group,'date':day,
              'timezone':'America/Denver','coverage':'selected-calls-only',
              'coverage_note':'Completed records in a fixed snapshot, not a complete day or complete reception. Radio IDs alone do not verify agency or speaker.',
              'snapshot_at':snapshot['captured_at'],'method':METHOD,'count':len(calls),
              'enableTranscription':False,'human_validated':False,'calls':calls}
        path=dest/f'{group}-{day}.json';path.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n');paths.append(str(path.relative_to(ROOT)))
    report={'date':'2026-12-19','target_branch':'staging','bucket':'utah-county-radio',
            'snapshot_at':snapshot['captured_at'],'snapshot_records':len(snapshot['keys']),
            'reconciled_calls':len(seen),'talkgroups':len({g for g,d in groups}),
            'talkgroup_days':len(groups),'needs_audio_review':review,'human_verified':0,
            'method':METHOD,'methods':dict(methods),'files':paths,
            'input_sha256':hashlib.sha256(args.input.read_bytes()).hexdigest(),
            'decisions_sha256':hashlib.sha256(args.decisions.read_bytes()).hexdigest(),
            'preserved_source_passes':True,'existing_canonical_calls_changed':0,
            'sensitive_content_public_staging_approved':True,
            'publication_scope':'Reconciliation records in staging; no website, D1, main or R2 transcript mutations.',
            'additional_live_work_excluded':'Workers continue; later checkpoints are outside this snapshot.'}
    out=ROOT/'findings/utah-county-reconciliation-2026-12-19.json'
    out.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k!='files'},indent=2))


if __name__=='__main__':
    main()
