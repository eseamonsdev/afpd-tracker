"""Matched paid Sol pilot, immutable private artifacts, no canonical writes."""
import argparse, collections, concurrent.futures, hashlib, json, os, pathlib, re, subprocess
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
import contextual_radio_reconcile_v2 as old
CAP=4_750_000
ROOT='contextual-reconciliation/association-sol-v3/'
ORIGIN=old.run_root('53079240310-1')
AUTH='sol-context-v3-20261231-controlled-475'
MODES=('transcript','association_b','association_c')
LANES=5
ASSOC_SYSTEM=old.ASSOCIATION_SYSTEM+""" Directory snapshots map callsigns to possible assignments, not to the actual speaker; a candidate may be the addressee. Both boundary assignments may be plausible. Rank up to four most relevant candidates, with short rationales and specific evidence references. Avoid repeating evidence, and return no evidence-free guesses."""
def root(run):
    if not re.fullmatch(r'\d+-\d+',run):raise ValueError('Invalid run ID')
    return ROOT+run+'/'
def hints(case,ctx):
    # Only target raw ASR is used. Names are spelling options, not proof the speaker's name was spoken.
    raw=' '.join(x['text'] for x in case['passes'].values())
    options={}
    for radio in ctx['radio_candidates']:
        for c in radio['candidates']:
            for name in [c['name'],*old.tokens(c['name'])]:
                if len(name)<4:continue
                score=max(old.candidate_score(name,raw),old.phonetic_score(name,raw))
                if score>=.78:options[name]=max(score,options.get(name,0))
    return [{'spelling':n,'raw_match_score':round(s,3)} for n,s in sorted(options.items(),key=lambda x:(-x[1],x[0]))[:8]]
def payload(c,mode,max_output):
    if mode=='transcript':
        # No neighboring text, speaker labels, radio IDs, or association analysis.
        inp=old.model_input(c,'transcription')
        inp['target_supported_name_spelling_options']=c['spelling_options']
        system=old.SYSTEM+' Additional target-supported spelling options are NOT evidence the name was spoken; use only if warranted by the target passes.'
        schema=old.SCHEMA
    else:
        ctx=c['context_b' if mode=='association_b' else 'context_c']
        inp={'target':{k:c[k] for k in ('id','date','talkgroup','epoch','radio_ids','passes')},'association_context':ctx,'reference_candidates':c['references']}
        if mode=='association_c':inp['neighboring_raw_asr']=c['neighbors']
        system=ASSOC_SYSTEM;schema=old.ASSOC_SCHEMA
    return {'model':old.SOL_MODEL,'store':False,'service_tier':'default','prompt_cache_options':{'ttl':'30m'},'input':[{'role':'system','content':system},{'role':'user','content':old.encode(inp).decode()}],'max_output_tokens':max_output,'reasoning':{'effort':'low'},'text':{'format':{'type':'json_schema','name':'radio_'+mode,'strict':True,'schema':schema}}}
def post(endpoint,body):
    key=os.environ.get('OPENAI_API_KEY')
    if not key:raise RuntimeError('Missing API secret')
    req=Request('https://api.openai.com/v1/responses'+endpoint,data=old.encode(body),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},method='POST')
    try:
        with urlopen(req,timeout=180) as resp:return json.load(resp)
    except HTTPError as e:raise RuntimeError('HTTP '+str(e.code)) from None
    except (TimeoutError,URLError):raise RuntimeError('Network failure; no retry') from None
def reserve(c,mode):
    cap=800 if mode=='transcript' else 1400
    p=payload(c,mode,cap)
    d=post('/input_tokens',{k:p[k] for k in ('model','input','reasoning','text')})
    n=d.get('input_tokens')
    if type(n)!=int or not 0<n<271000:raise ValueError('Unusable token count')
    return {'counted_input_tokens':n,'input_token_margin':256,'max_output_tokens':cap,'reserved_microdollars':((n+256)*5+1)//2+cap*10,'payload_sha256':hashlib.sha256(old.encode(p)).hexdigest()}
def infer(c,mode,r):
    p=payload(c,mode,r['max_output_tokens'])
    if hashlib.sha256(old.encode(p)).hexdigest()!=r['payload_sha256']:raise ValueError('Unreserved payload')
    d=post('',p);usage=d.get('usage',{})
    debit=old.worst_usage_cost(usage,r)
    result={'status':d.get('status'),'usage':usage,'debit':debit,'response_id':d.get('id'),'prompt_sha256':r['payload_sha256']}
    texts=[x.get('text','') for o in d.get('output',[]) for x in o.get('content',[]) if x.get('type')=='output_text']
    if d.get('status')!='completed' or len(texts)!=1:
        return {**result,'status':'incomplete','reason':(d.get('incomplete_details') or {}).get('reason'),'partial_output':texts}
    try:answer=json.loads(texts[0])
    except ValueError:return {**result,'status':'malformed','partial_output':texts}
    if set(answer)!=(set(old.SCHEMA['required']) if mode=='transcript' else set(old.ASSOC_SCHEMA['required'])):return {**result,'status':'malformed'}
    if mode!='transcript':
        ctx=c['context_b' if mode=='association_b' else 'context_c']
        neighbors=c['neighbors'] if mode=='association_c' else []
        allowed_clips={c['id']}|{n['id'] for n in neighbors}
        radios=set(c['radio_ids'])|{r for n in neighbors for r in n['radio_ids']}
        evidence=[o for r in ctx['radio_candidates'] for candidate in r['candidates'] for k in ('earlier','later','same_day') for o in candidate[k]]
        allowed_evidence={str(o['evidence_id']) for o in evidence}
        for a in answer['candidates']:
            a['invalid_source_refs']=[x for x in a['clip_ids'] if x not in allowed_clips]+[x for x in a['association_evidence_ids'] if x not in allowed_evidence]
            a['invalid_radio_id']=a['radio_id'] not in radios
            if a['invalid_source_refs'] or a['invalid_radio_id']:a['confidence']='insufficient'
    return {**result,'result':answer}
def prep(s3,prefix,run):
    # Claim once per explicit authorization. No later rerun can repeat spending.
    s3.put_object(Bucket=old.BUCKET,Key=ROOT+'authorizations/'+AUTH+'.json',Body=old.encode({'run':run,'cap':CAP}),ContentType='application/json',IfNoneMatch='*')
    plan=old.get(s3,ORIGIN+'plan.json');gold=old.get(s3,ORIGIN+'gold.json')
    cases=[c for lane in range(plan['lanes']) for c in old.get(s3,ORIGIN+f'input-{lane}.json')]
    snapshot=old.get(s3,'contextual-reconciliation/context-snapshots/20270101-verified-pilot-v1.json')
    prior=old.get(s3,'contextual-reconciliation/association-benchmarks/53083360890-1/report.json')
    # Exactly same frozen cohort, verified references unavailable to model stages.
    if len(cases)!=len(gold) or len(cases)!=184:raise ValueError('Frozen cohort mismatch')
    contexts=json.loads(subprocess.run(['node',str(pathlib.Path(__file__).with_name('prepare_association_reconcile_v3.cjs'))],input=json.dumps({'snapshot':snapshot,'cases':cases}),text=True,capture_output=True,check=True).stdout)
    index={x['id']:x for x in contexts}
    baseline={}
    available=[]
    for c in cases:
        result=old.optional_get(s3,ORIGIN+'results/'+c['id']+'.json')
        if not result:
            tr=old.optional_get(s3,ORIGIN+'partial/'+c['id']+'-transcription.json')
            if not tr:continue
            result={'ai_contextual':tr,'association_analysis':None,'audio_sha256':c['audio_sha256']}
        if result['audio_sha256']!=c['audio_sha256'] or gold[c['id']]['audio_sha256']!=c['audio_sha256']:raise ValueError('Identity mismatch')
        baseline[c['id']]=result
        c['context_b']=index[c['id']]['without_neighbors'];c['context_c']=index[c['id']]['with_neighbors'];c['spelling_options']=hints(c,c['context_b'])
        # If new context adds no target-supported hint, reuse original transcript exactly.
        c['reuse_transcript']=not c['spelling_options']
        available.append(c)
    # Round-robin by date/TG and distribute to independently bounded lanes.
    available.sort(key=lambda c:(c['date'],str(c['talkgroup']),c['id']))
    buckets=collections.defaultdict(collections.deque)
    for c in available:buckets[(c['date'],str(c['talkgroup']))].append(c)
    ordered=[]
    while buckets:
        for k,q in list(buckets.items()):
            ordered.append(q.popleft())
            if not q:del buckets[k]
    for i in range(LANES):old.put(s3,prefix+f'input-{i}.json',ordered[i::LANES])
    old.put(s3,prefix+'gold.json',gold);old.put(s3,prefix+'cached-baseline.json',baseline)
    # Prior verified pilot association gold kept private and not passed to model.
    old.put(s3,prefix+'association-gold.json',[{k:r.get(k) for k in ('id','case_id','date','radio_id','expected')} for r in prior['rows'] if r.get('expected')])
    old.put(s3,prefix+'plan.json',{'clips':len(ordered),'frozen_clips':len(cases),'cap_microdollars':CAP,'lanes':LANES,'budget_per_lane':CAP//LANES,'cached_transcripts':sum(c['reuse_transcript'] for c in ordered),'model':old.SOL_MODEL})
    print(json.dumps({'clips':len(ordered),'cached_transcripts':sum(c['reuse_transcript'] for c in ordered),'cap_microdollars':CAP,'lanes':LANES}),flush=True)
def lane(s3,prefix,i):
    plan=old.get(s3,prefix+'plan.json');budget=plan['budget_per_lane']
    if budget*LANES!=CAP:raise ValueError('Invalid partition')
    cases=old.get(s3,prefix+f'input-{i}.json');spent=0;actual=0;counts=collections.Counter()
    for c in cases:
        modes=[m for m in MODES if m!='transcript' or not c['reuse_transcript']]
        # Count exact requests before spending; require all arms fit for matched comparison.
        try:rs={m:reserve(c,m) for m in modes}
        except Exception as e:
            print(json.dumps({'lane':i,'count_error':str(e)[:100]}),flush=True);break
        if spent+sum(r['reserved_microdollars'] for r in rs.values())>budget:
            counts['budget_deferred']+=1;continue
        for m in modes:
            r=rs[m];key=prefix+'claims/'+c['id']+'-'+m+'.json'
            s3.put_object(Bucket=old.BUCKET,Key=key,Body=old.encode(r),ContentType='application/json',IfNoneMatch='*')
            try:out=infer(c,m,r)
            except Exception as e:
                spent+=r['reserved_microdollars'];counts['failed']+=1
                old.put(s3,prefix+'results/'+c['id']+'-'+m+'.json',{'status':'failed','error':str(e)[:160],'debit':r['reserved_microdollars']})
                if any(x in str(e) for x in ('HTTP 401','HTTP 403','HTTP 429','outside reserved bound')):raise
                continue
            spent+=out['debit'];actual+=old.usage_microdollars(out.get('usage',{}));counts[m+'_'+out['status']]+=1
            old.put(s3,prefix+'results/'+c['id']+'-'+m+'.json',out)
        counts['cases_attempted']+=1
        if counts['cases_attempted']%5==0:print(json.dumps({'lane':i,'debit_microdollars':spent,'counts':dict(counts)}),flush=True)
    old.put(s3,prefix+f'lane-{i}.json',{'debit_microdollars':spent,'estimated_cost_microdollars':actual,'counts':dict(counts)})
    print(json.dumps({'lane':i,'debit_microdollars':spent,'estimated_cost_microdollars':actual,'counts':dict(counts)}),flush=True)
def score(s3,prefix):
    gold=old.get(s3,prefix+'gold.json');base=old.get(s3,prefix+'cached-baseline.json')
    cases=[c for i in range(LANES) for c in old.get(s3,prefix+f'input-{i}.json')]
    gassoc=old.get(s3,prefix+'association-gold.json');rows=[];aggregate=collections.Counter();assoc=collections.defaultdict(collections.Counter)
    for c in cases:
        oid=c['id'];results={m:old.optional_get(s3,prefix+'results/'+oid+'-'+m+'.json') for m in MODES}
        cached=base[oid]['ai_contextual']['result'];new=cached if c['reuse_transcript'] else (results['transcript'] or {}).get('result')
        item={'id':oid,'date':c['date'],'talkgroup':c['talkgroup'],'truth':gold[oid]['text'],'cached':cached,'new':new,'results':results,'spelling_options':c['spelling_options'],'context_b':c['context_b'],'context_c':c['context_c']}
        if new:
            truth=old.tokens(gold[oid]['text']);a=old.edit_distance(truth,old.tokens(cached['transcript']));b=old.edit_distance(truth,old.tokens(new['transcript']))
            aggregate.update({'scored':1,'words':len(truth),'baseline_errors':a,'new_errors':b,'improved':int(b<a),'deteriorated':int(b>a),'unchanged':int(b==a),'cached_unchanged_input':int(c['reuse_transcript']),'baseline_review':int(cached['needs_review']),'new_review':int(new['needs_review']),'baseline_unclear':int(old.unclear(cached['review_transcript'])),'new_unclear':int(old.unclear(new['review_transcript'])),'baseline_unsupported_word_occurrences':sum((collections.Counter(old.tokens(cached['transcript']))-collections.Counter(truth)).values()),'new_unsupported_word_occurrences':sum((collections.Counter(old.tokens(new['transcript']))-collections.Counter(truth)).values())})
            item['word_errors']={'baseline':a,'new':b}
        for g in gassoc:
            if g['case_id']!=oid or g['id']!=oid:continue
            if not all(out and out.get('result') for out in (base[oid].get('association_analysis'),results['association_b'],results['association_c'])):continue
            expected=str(g['expected']).lower()
            for m,out in [('association_a',base[oid].get('association_analysis')),('association_b',results['association_b']),('association_c',results['association_c'])]:
                if not out or not out.get('result'):continue
                candidates=[str(a['name_or_callsign']).lower() for a in out['result']['candidates'] if str(a['radio_id'])==str(g['radio_id']) and a['confidence'] not in ('insufficient','conflict')]
                assoc[m].update({'total':1,'exact_name_in_candidates':int(expected in candidates),'top1_exact':int(bool(candidates) and candidates[0]==expected)})
        if results['association_b'] and results['association_c'] and results['association_b'].get('result') and results['association_c'].get('result'):aggregate['paired_association_clips']+=1
        rows.append(item)
    reports=[old.get(s3,prefix+f'lane-{i}.json') for i in range(LANES)]
    debit=sum(r['debit_microdollars'] for r in reports)
    if debit>CAP:raise ValueError('Budget invariant')
    result={'transcription':dict(aggregate),'association_exact_name':{k:dict(v) for k,v in assoc.items()},'debit_microdollars':debit,'estimated_cost_microdollars':sum(r['estimated_cost_microdollars'] for r in reports),'lanes':reports}
    old.put(s3,prefix+'details.json',rows);old.put(s3,prefix+'score.json',result);print(json.dumps(result),flush=True)
def main():
    p=argparse.ArgumentParser();p.add_argument('phase',choices=['prepare','lane','score']);p.add_argument('--run',required=True);p.add_argument('--lane',type=int)
    a=p.parse_args();s3=old.private_client();prefix=root(a.run)
    if a.phase=='prepare':prep(s3,prefix,a.run)
    elif a.phase=='lane':lane(s3,prefix,a.lane)
    else:score(s3,prefix)
if __name__=='__main__':main()
