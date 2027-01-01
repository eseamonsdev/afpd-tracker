"""Configurable, read-only source reconciliation; private outputs, explicit budget."""
import argparse, collections, concurrent.futures, datetime, hashlib, json, os, pathlib, re, subprocess
import contextual_radio_reconcile_v2 as old
import association_reconcile_v3 as v3
import selected_sol_refinements as enhanced

ROOT='contextual-reconciliation/selected-sol-v1/'
SNAPSHOT='contextual-reconciliation/context-snapshots/20270101-verified-pilot-v1.json'
LAW2='contextual-reconciliation/law2-5922-prefixes-1458-1459-all-dates/53121169320-1/law2-5922-prefixes-1458-1459-all-dates.json'
LANES=8
CROSS_INVENTORY='utah-county-site-month-zips/11-field-6001-6036-radio-inventory/'
FOLDERS={5922:'law-2',6001:'car-to-car',6036:'6036'}
MODES=('transcript','association_c')
def validate(q):
    a,b=map(datetime.date.fromisoformat,(q['start_date'],q['end_date']))
    if a>b or (b-a).days>92 or a<datetime.date(2026,7,1):raise ValueError('Invalid date range')
    if not isinstance(q['talkgroups'],list) or not q['talkgroups'] or len(set(q['talkgroups']))!=len(q['talkgroups']) or any(type(x)!=int or not 1<=x<=65535 for x in q['talkgroups']):raise ValueError('Invalid talkgroups')
    if any(not re.fullmatch(r'[0-9]{4,8}',x) for x in q['radio_prefixes']):raise ValueError('Invalid radio prefixes')
    if any(not re.fullmatch(r'[A-Za-z0-9_-]+',x) for x in q.get('clip_ids',[])):raise ValueError('Invalid clip IDs')
    if not isinstance(q.get('radio_ids_exact',[]),list) or any(not isinstance(x,str) or not re.fullmatch(r'[0-9]{1,12}',x) for x in q.get('radio_ids_exact',[])):raise ValueError('Invalid exact radio IDs')
    if type(q.get('apply_to_calls',False)) is not bool or (q.get('apply_to_calls') and q.get('holdout_origin')):raise ValueError('Writeback is an explicit non-benchmark choice')
    if type(q['limit'])!=int or not 1<=q['limit']<=2000 or type(q['neighbors'])!=int or not 0<=q['neighbors']<=2:raise ValueError('Invalid limit or neighbors')
    if type(q['budget_microdollars'])!=int or not 0<=q['budget_microdollars']<=15_000_000:raise ValueError('Invalid budget')
    if q['mode'] not in ('prepare_only','paid') or (q['mode']=='paid' and (not q['budget_microdollars'] or not re.fullmatch(r'[A-Za-z0-9_-]{8,80}',q.get('authorization','')))):raise ValueError('Authorization required')
    if q.get('holdout_origin'):
        if not re.fullmatch(r'\d+-\d+',q['holdout_origin']) or q.get('cross_limit')!=200 or q['limit']!=400 or q['start_date']!='2026-11-01' or q['end_date']!='2026-11-30' or set(q['talkgroups'])!=set(FOLDERS):raise ValueError('Invalid mixed holdout scope')
    exclusions=q.get('exclude_runs',[])
    if not isinstance(exclusions,list) or any(not isinstance(v,str) or not re.fullmatch(r'\d+-\d+',v) for v in exclusions) or len(set(exclusions))!=len(exclusions) or (exclusions and not q.get('holdout_origin')) or q.get('holdout_origin') in exclusions:raise ValueError('Invalid additional excluded cohorts')
    return [(a+datetime.timedelta(days=i)).isoformat() for i in range((b-a).days+1)]
def ids(c):
    return sorted({str(x) for x in c.get('radio_ids',[]) + [v.get('src') for v in c.get('srcList',[])] if str(x).isdigit()})
def epoch(c):
    return c.get('epoch') or int(datetime.datetime.fromisoformat((c.get('timestamp_utc') or c['time']).replace('Z','+00:00')).timestamp())
def selects(c,q):
    explicit=q.get('clip_ids',[])
    return (not explicit or c['id'] in explicit) and (not q.get('radio_ids_exact') or bool(set(ids(c)) & set(q['radio_ids_exact']))) and (not q['radio_prefixes'] or any(r.startswith(tuple(q['radio_prefixes'])) for r in ids(c)))
def select_indices(calls,q):
    chosen={}
    for i,c in enumerate(calls):
        if not selects(c,q):continue
        for j in range(max(0,i-q['neighbors']),min(len(calls),i+q['neighbors']+1)):
            if abs(calls[j]['epoch']-c['epoch'])<=120:chosen.setdefault(j,[]).append(c['id'])
    return chosen
def full(rec):
    return rec and set(rec.get('passes',{}))==set(old.PASS_NAMES) and all(isinstance(rec['passes'][m].get('text'),str) for m in old.PASS_NAMES)
def collect(s3,day,tg,q):
    sources=[]
    if tg in FOLDERS and not q.get('apply_to_calls'):
        path=old.ROOT/'public/records/openmhz'/('openmhz-afpd-'+FOLDERS[tg]+'-'+day)/'calls.json'
        if path.is_file():
            doc=old.read_json(path); calls=doc['calls']
            cp=old.checkpoint_records(tg,day,calls)
            sources.append((str(path.relative_to(old.ROOT)),calls,lambda c,cp=cp:cp.get(c.get('original_filename'))))
    pre=f'dcfems/{tg}/{day}/'
    doc=old.optional_get(s3,pre+'calls.json')
    if doc:
        keys={}
        for page in s3.get_paginator('list_objects_v2').paginate(Bucket=old.BUCKET,Prefix=pre+'transcription/'):
            for item in page.get('Contents',[]):
                m=re.fullmatch(re.escape(pre)+r'transcription/([0-9a-f]{64})/([A-Za-z0-9_-]+)\.json',item['Key'])
                if m:keys.setdefault(m[2],[]).append((item['LastModified'],item['Key'],m[1]))
        def county(c):
            for _,key,signature in sorted(keys.get(c['id'],[]),reverse=True):
                r=old.get(s3,key);a=r.get('audio',{})
                if full(r) and (r.get('call_id'),r.get('epoch'),r.get('settings_sha256'))==(c['id'],c['epoch'],signature) and (a.get('sha256'),a.get('verified'),a.get('key'))==(c.get('sha256'),True,pre+c.get('original_filename','')) and re.fullmatch(r'[0-9a-f]{64}',str(c.get('sha256'))):
                    return {'passes':r['passes'],'checkpoint':{'bucket':old.BUCKET,'key':key,'settings_sha256':signature}}
            return None
        sources.append((pre+'calls.json',doc['calls'],county))
    out=[];seen=set()
    for path,raw,loader in sources:
        calls=sorted([{**c,'id':c.get('id',c.get('_id')),'epoch':epoch(c),'radio_ids':ids(c)} for c in raw],key=lambda c:(c['epoch'],c['id']))
        chosen=select_indices(calls,q);cache={}
        def record(i):
            if i not in cache:cache[i]=loader(calls[i])
            return cache[i]
        for i,anchors in chosen.items():
            c=calls[i];k=(c['epoch'],c.get('sha256'))
            if q.get('apply_to_calls'):
                from apply_selected_sol_results import protected
                if protected(c):continue
            if k in seen or not re.fullmatch(r'[0-9a-f]{64}',str(c.get('sha256'))):continue
            cp=record(i)
            if not full(cp):continue
            neighbors=[]
            for j in range(max(0,i-2),min(len(calls),i+3)):
                n=calls[j]
                if j==i or abs(n['epoch']-c['epoch'])>120:continue
                np=record(j);neighbors.append({'id':n['id'],'offset_seconds':n['epoch']-c['epoch'],'radio_ids':n['radio_ids'],'raw_checkpoint_available':bool(full(np)),'passes':{k:v['text'] for k,v in old.raw_passes(np).items()} if full(np) else {}})
            out.append({'id':c['id'],'date':day,'talkgroup':tg,'epoch':c['epoch'],'filename':c.get('original_filename'),'audio_sha256':c['sha256'],'radio_ids':c['radio_ids'],'passes':old.raw_passes(cp),'checkpoint':cp['checkpoint'],'neighbors':neighbors,'selection_anchors':anchors,'manifest':path,'prior_transcript':c.get('transcript'),'prior_validated':bool(c.get('validated'))})
            seen.add(k)
    return out
def law2_context(ctx,case,report):
    # Strictly other-day evidence; never use transcript numbering as canonical clip IDs.
    for r in ctx['radio_candidates']:
        rid=r['radio_id'];data=report.get('radios',{}).get(rid,{})
        candidates=[]
        for sign,item in data.get('callsign_candidates',{}).items():
            ev=[e for e in item['evidence'] if e['date']!=case['date'] and e['date']>='2026-07-01']
            ev.sort(key=lambda e:(abs((datetime.date.fromisoformat(e['date'])-datetime.date.fromisoformat(case['date'])).days),e['date'],e['clip']))
            observations=[]
            for e in ev[:3]:
                eid='law2-'+hashlib.sha256(old.encode([rid,sign,e['date'],e['clip'],e['evidence_clip'],e['relationship']])).hexdigest()[:20]
                observations.append({'evidence_id':eid,'date':e['date'],'talkgroup':5922,'radio_id':rid,'status':'unverified_callsign_cue','relationship':e['relationship'],'transcript_path':e['transcript_path'],'source_clip_number':e['clip'],'evidence_clip_number':e['evidence_clip'],'transcript_verified':e['transcript_verified'],'identity_confirmation':False})
            if observations:candidates.append({'name':sign,'score':0,'source':'law2_unverified_callsign_cue','identity_confirmation':False,'confirmed_dates':[],'other_radio_ids':[],'earlier':[e for e in observations if e['date']<case['date']],'later':[e for e in observations if e['date']>case['date']],'same_day':[]})
        r['candidates']+=sorted(candidates,key=lambda x:-len(x['earlier']+x['later']))[:4]
    return ctx
def prepare(s3,prefix,q,run):
    dates=validate(q)
    if q['mode']=='paid':
        s3.put_object(Bucket=old.BUCKET,Key=ROOT+'authorizations/'+q['authorization']+'.json',Body=old.encode({'run':run,'request':q}),ContentType='application/json',IfNoneMatch='*')
    if q.get('source_run'):
        if q['mode']!='paid' or not re.fullmatch(r'\d+-\d+',q['source_run']):raise ValueError('Invalid frozen source run')
        origin=ROOT+q['source_run']+'/'
        p=old.get(s3,origin+'plan.json')
        scope=('start_date','end_date','talkgroups','radio_prefixes','radio_ids_exact','clip_ids','limit','neighbors','apply_to_calls','holdout_origin','exclude_runs','cross_limit')
        if p['request']['mode']!='prepare_only' or p['selected']!=q['limit'] or any(p['request'].get(k)!=q.get(k) for k in scope):raise ValueError('Frozen selection does not match authorized scope')
        for i in range(LANES):
            cases=old.get(s3,origin+f'input-{i}.json')
            old.put(s3,prefix+f'input-{i}.json',cases)
        for name in ('blind-review-input.json','comparison-reference.json'):
            old.put(s3,prefix+name,old.get(s3,origin+name))
        plan={**p,'request':q,'budget_per_lane':q['budget_microdollars']//LANES,'frozen_source_run':q['source_run']}
        old.put(s3,prefix+'plan.json',plan);print(json.dumps(plan),flush=True)
        if q.get('replay_source_run'):
            if not re.fullmatch(r'\d+-\d+',q['replay_source_run']):raise ValueError('Invalid replay source run')
            enhanced.replay(s3,prefix,ROOT+q['replay_source_run']+'/')
        return
    primary_pairs=[(d,tg,q) for d in dates for tg in q['talkgroups']]
    excluded_ids=set();excluded_audio=set();cross_pairs=[]
    if q.get('holdout_origin'):
        for old_run in [q['holdout_origin'],*q.get('exclude_runs',[])]:
            prior=old.get(s3,ROOT+old_run+'/blind-review-input.json')
            if len(prior)!=400 or len({c['id'] for c in prior})!=400:raise ValueError('Prior cohort not 400 unique clips')
            excluded_ids.update(c['id'] for c in prior);excluded_audio.update(c['audio_sha256'] for c in prior)
        watch=old.get(s3,CROSS_INVENTORY+'watchlist.json');coverage=old.get(s3,CROSS_INVENTORY+'manifest-coverage.json')
        watch_ids=watch['radio_ids']
        cq={**q,'radio_ids_exact':watch_ids,'radio_prefixes':[],'neighbors':0}
        cross_pairs=[(r['date'],int(r['talkgroup']),cq) for r in coverage if r['matching_audio']>0 and int(r['talkgroup']) not in FOLDERS and r['date'] in dates]
        if not cross_pairs:raise ValueError('No qualifying cross-channel inventory')
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        groups=list(pool.map(lambda pair:collect(s3,*pair),primary_pairs+cross_pairs))
    available=sum(map(len,groups));selected=[];seen=set(excluded_ids);seen_audio=set(excluded_audio)
    def choose(groups,limit):
        result=[];queues=[collections.deque(sorted(g,key=lambda c:(-len(set(x['text'] for x in c['passes'].values())),c['epoch']))) for g in groups]
        while any(queues) and len(result)<limit:
            for queue in queues:
                while queue:
                    c=queue.popleft();k=(c['talkgroup'],c['epoch'],c['audio_sha256'])
                    if c['id'] not in seen and k not in seen and c['audio_sha256'] not in seen_audio:
                        result.append(c);seen.update((c['id'],k));seen_audio.add(c['audio_sha256']);break
                if len(result)>=limit:break
        return result
    if cross_pairs:
        core=choose(groups[:len(primary_pairs)],q['limit']-q['cross_limit'])
        cross=choose(groups[len(primary_pairs):],q['cross_limit'])
        if len(core)!=200 or len(cross)!=200:raise ValueError(f'Mixed holdout insufficient: {len(core)} primary, {len(cross)} cross; no API calls')
        selected=[c for pair in zip(core,cross) for c in pair]
        assert len({c['id'] for c in selected})==400 and not (excluded_audio & {c['audio_sha256'] for c in selected}) and not (excluded_ids & {c['id'] for c in selected})
    else:selected=choose(groups,q['limit'])
    if not selected:raise ValueError('No complete identity-matched three-pass clips')
    if q['mode']=='paid' and len(selected)!=q['limit']:raise ValueError('Fewer eligible clips than requested; no API calls')
    snap=old.get(s3,SNAPSHOT); report=old.get(s3,LAW2)
    if not report.get('summary',{}).get('complete'):raise ValueError('Incomplete Law 2 evidence')
    refs=[old.read_json(old.ROOT/'transcription-helpers'/p) for p in old.REF_FILES[:2]]
    ctx=json.loads(subprocess.run(['node',str(pathlib.Path(__file__).with_name('prepare_association_reconcile_v3.cjs'))],input=json.dumps({'snapshot':snap,'cases':selected}),text=True,capture_output=True,check=True).stdout)
    index={x['id']:x for x in ctx};gold={r['id']:r for r in snap['candidates'] if old.eligible(r,1)}
    comparison={};review=[]
    for c in selected:
        cid=c['id'];c['references']=old.select_references(c,*refs);c['examples']=[]
        c['context_b']=index[cid]['without_neighbors'];c['spelling_options']=v3.hints(c,c['context_b'])
        c['context_c']=law2_context(index[cid]['with_neighbors'],c,report)
        g=gold.get(cid)
        comparison[cid]={'prior_transcript':c.pop('prior_transcript'),'prior_validated':c.pop('prior_validated'),'verified_text':g['transcript'] if g and g['audio_sha256']==c['audio_sha256'] else None}
        review.append({k:c[k] for k in ('id','date','talkgroup','epoch','audio_sha256','passes','references','spelling_options')})
    for i in range(LANES):
        lane_cases=[c for j,c in enumerate(selected) if (j+(j//LANES if cross_pairs else 0))%LANES==i]
        old.put(s3,prefix+f'input-{i}.json',lane_cases)
    old.put(s3,prefix+'blind-review-input.json',review);old.put(s3,prefix+'comparison-reference.json',comparison)
    plan={'request':q,'eligible':available,'selected':len(selected),'lanes':LANES,'budget_per_lane':q['budget_microdollars']//LANES,'fresh_required':True,'existing_verified_references':sum(v['verified_text'] is not None for v in comparison.values()),'dates':dict(collections.Counter(c['date'] for c in selected)),'talkgroups':dict(collections.Counter(str(c['talkgroup']) for c in selected)),'holdout_prior_excluded':len(excluded_ids),'holdout_prior_audio_hashes':len(excluded_audio),'cross_inventory':CROSS_INVENTORY if cross_pairs else None,'primary_count':sum(c['talkgroup'] in FOLDERS for c in selected),'cross_count':sum(c['talkgroup'] not in FOLDERS for c in selected),'law2_evidence_source':LAW2,'historical_snapshot':SNAPSHOT}
    plan['benchmark_cost_estimate_microdollars']=len(selected)*13975
    plan['estimate_basis']='400-clip v5 standard API benchmark; actual/reserved costs can vary; no charge in prepare_only'
    old.put(s3,prefix+'plan.json',plan);print(json.dumps(plan),flush=True)
def lane(s3,prefix,i):
    p=old.get(s3,prefix+'plan.json');q=p['request']
    if q['mode']!='paid':raise ValueError('Not paid')
    spent=actual=0;counts=collections.Counter()
    for c in old.get(s3,prefix+f'input-{i}.json'):
        try:rs={m:enhanced.reserve(c,m) for m in MODES}
        except Exception as e:counts['token_count_failed']+=1;print(str(e)[:120],flush=True);break
        if spent+sum(x['reserved_microdollars'] for x in rs.values())>p['budget_per_lane']:
            counts['budget_deferred']+=1;continue
        for m,r in rs.items():
            s3.put_object(Bucket=old.BUCKET,Key=prefix+'claims/'+c['id']+'-'+m+'.json',Body=old.encode(r),ContentType='application/json',IfNoneMatch='*')
            try:out=enhanced.infer(c,m,r)
            except Exception as e:
                out={'status':'failed','error':str(e)[:160],'debit':r['reserved_microdollars']}
            spent+=out['debit'];actual+=old.usage_microdollars(out.get('usage',{}));counts[m+'_'+out['status']]+=1
            old.put(s3,prefix+'results/'+c['id']+'-'+m+'.json',out)
            if 'outside reserved bound' in out.get('error','') or any(x in out.get('error','') for x in ('HTTP 401','HTTP 403','HTTP 429')):raise RuntimeError('Stop lane after API or billing failure')
        counts['attempted']+=1
        if counts['attempted']%10==0:print(json.dumps({'lane':i,'spent':spent,'counts':dict(counts)}),flush=True)
    summary={'debit_microdollars':spent,'estimated_cost_microdollars':actual,'counts':dict(counts)}
    old.put(s3,prefix+f'lane-{i}.json',summary);print(json.dumps(summary),flush=True)
def score(s3,prefix):
    p=old.get(s3,prefix+'plan.json'); refs=old.get(s3,prefix+'comparison-reference.json'); rows=[];n=collections.Counter();strata=collections.defaultdict(collections.Counter)
    for i in range(LANES):
        for c in old.get(s3,prefix+f'input-{i}.json'):
            cid=c['id'];out={m:old.optional_get(s3,prefix+'results/'+cid+'-'+m+'.json') for m in MODES}
            r=(out['transcript'] or {}).get('result');ref=refs[cid];n['selected']+=1
            st=strata['primary_channels' if c['talkgroup'] in FOLDERS else 'cross_channel'];st['selected']+=1;st['raw_three_pass_exact_agreement']+=len({enhanced.normalized(v['text']) for v in c['passes'].values()})==1
            row={'case':c,'reference':ref,'results':out}
            if r:
                n['fresh_reconciled']+=1;n['needs_review']+=int(r['needs_review']);st['reconciled']+=1;st['needs_review']+=int(r['needs_review']);st['clips_with_alternatives']+=bool(r.get('searchable_alternatives'));st['searchable_alternatives']+=len(r.get('searchable_alternatives',[]));st['primary_preserved_by_discovery']+=r.get('alternative_audit',{}).get('fixed_primary')==r['transcript'];st['optional_phonetic_leads']+=len(r.get('phonetic_leads',[]));st['normalized_search_aliases']+=len(r.get('normalized_search_aliases',[]));st['reference_spelling_alternatives']+=sum(o.get('support_basis','').startswith('target_reference_spelling') for g in r.get('alternative_groups',[]) for o in g['options']);st['missing_searchable_alt_display']+=sum(not enhanced.passage(o,r['discovery_transcript']) for o in r.get('searchable_alternatives',[]))
                if ref['verified_text'] is not None:
                    truth=old.tokens(ref['verified_text']);n['verified_scored']+=1;n['verified_words']+=len(truth)
                    n['api_word_errors']+=old.edit_distance(truth,old.tokens(r['transcript']))
                    for mode,v in c['passes'].items():n[mode+'_word_errors']+=old.edit_distance(truth,old.tokens(v['text']))
                if ref['prior_transcript'] is not None:n['prior_available']+=1;n['prior_differs']+=int(old.tokens(ref['prior_transcript'])!=old.tokens(r['transcript']))
            if (out['association_c'] or {}).get('result'):
                n['association_completed']+=1;st['association_completed']+=1
                for a in out['association_c']['result']['candidates']:
                    st['association_candidates']+=1;st['invalid_association_candidates']+=bool(a.get('invalid_radio_id') or a.get('invalid_source_refs'));st['historical_number_refs']+=len(a.get('historical_clip_number_refs',[]))
            rows.append(row)
    reports=[old.optional_get(s3,prefix+f'lane-{i}.json') for i in range(LANES)]
    summary={'counts':dict(n),'strata':{k:dict(v) for k,v in strata.items()},'complete_lane_reports':sum(x is not None for x in reports),'estimated_cost_microdollars':sum(x['estimated_cost_microdollars'] for x in reports if x),'debit_microdollars':sum(x['debit_microdollars'] for x in reports if x),'independent_review_pending':True}
    if summary['debit_microdollars']>p['request']['budget_microdollars']:raise ValueError('Budget invariant')
    old.put(s3,prefix+'details.json',rows);old.put(s3,prefix+'score.json',summary);print(json.dumps(summary),flush=True)
    if p['request'].get('replay_source_run') and p.get('frozen_source_run'):
        enhanced.compare(s3,prefix,ROOT+p['request']['replay_source_run']+'/',ROOT+p['frozen_source_run']+'/')
def main():
    a=argparse.ArgumentParser();a.add_argument('phase',choices=['prepare','lane','score']);a.add_argument('--run',required=True);a.add_argument('--lane',type=int);a.add_argument('--request',default='scripts/selected-sol-request.json');args=a.parse_args()
    if not re.fullmatch(r'\d+-\d+',args.run):raise ValueError('Invalid run ID')
    s3=old.private_client();prefix=ROOT+args.run+'/'
    if args.phase=='prepare':prepare(s3,prefix,old.read_json(pathlib.Path(args.request)),args.run)
    elif args.phase=='lane':lane(s3,prefix,args.lane)
    else:score(s3,prefix)
if __name__=='__main__':main()

