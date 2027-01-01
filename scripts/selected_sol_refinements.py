"""Selected Sol refinement: replayable citation checks and target-only ASR safeguards."""
import collections, difflib, hashlib, json, re
import contextual_radio_reconcile_v2 as old
import association_reconcile_v3 as v3

VERSION='selected-sol-v2'
CONFIDENCE={'candidate','supporting','strong','insufficient','conflict'}
STOCK=re.compile(r"^(?:you|i|but|and|thank you(?:[.! ]+thank you)*|thanks for watching|thank you for watching|i'll see you next time|bye(?:-bye)?)[.!?\s]*$",re.I)
BEEP=re.compile(r"^(?:beep|bleep)(?:[,.!\s]+(?:beep|bleep))*[.!\s]*$",re.I)
# Parse a limited agency callsign pattern as a possible spelling, never an identity.
CALLSIGN=re.compile(r"\b(1[358]|[578])\s*[- ]?\s*(j|jay|juliet|day|g|gee)\s*[- ]?\s*(\d{1,3})\b",re.I)
def target_hints(case):
    passes=case['passes'];texts={k:v['text'] for k,v in passes.items()}
    hints=[]
    for name,raw in texts.items():
        for m in CALLSIGN.finditer(raw):
            marker=m[2].lower()
            choices=[m[1]+'J'+m[3]] if marker in {'j','jay','juliet','day'} else [m[1]+'J'+m[3],m[1]+'G'+m[3]]
            hints.append({'pass':name,'observed':m[0],'possible_spellings':choices,'not_identity_evidence':True})
    references=[]
    for ref in case.get('references',[]):
        name=ref.get('name') or ''
        # Only lexical/phonetic candidates already retrieved using target raw passes.
        forms=[name]+[x for x in ref.get('spoken_forms',[]) if isinstance(x,str)]
        for form in forms:
            ft=old.tokens(form)
            if not ft or len(''.join(ft))<5:continue
            norm=''.join(ft)
            for pn,raw in texts.items():
                words=old.tokens(raw)
                for width in range(max(1,len(ft)-1),len(ft)+2):
                    for i in range(len(words)-width+1):
                        observed=' '.join(words[i:i+width]);candidate=''.join(words[i:i+width])
                        if not .7<=len(candidate)/len(norm)<=1.4:continue
                        similarity=difflib.SequenceMatcher(None,norm,candidate).ratio()
                        if similarity>=.83 and (len(ft)>1 or len(norm)>=6):
                            references.append({'pass':pn,'observed':observed,'spelling':name if form==name else form,'score':round(similarity,3),'category':ref.get('category')})
    unique={}
    for x in sorted(references,key=lambda x:-x['score']):
        unique.setdefault((x['spelling'],x['observed']),x)
    low=[k for k,v in passes.items() if v.get('low_confidence')]
    blank=[k for k,t in texts.items() if not t.strip()]
    stock=[k for k,t in texts.items() if STOCK.fullmatch(t.strip())]
    beep=[k for k,t in texts.items() if BEEP.fullmatch(t.strip())]
    return {'callsign_spellings':hints[:12],'raw_supported_reference_spellings':list(unique.values())[:10],'low_confidence_passes':low,'blank_passes':blank,'stock_phrase_passes':stock,'non_speech_beep_passes':beep}
def payload(c,mode,max_output):
    p=v3.payload(c,mode,max_output)
    system=p['input'][0]['content']
    inp=json.loads(p['input'][1]['content'])
    if mode=='transcript':
        inp['target_only_quality_and_spelling_hints']=target_hints(c)
        system+=""" Prioritize meaningful domain speech, not simple majority voting when the candidate is a short stock phrase or a low-confidence ASR artifact. 'Thanks for watching', 'you', repetitive thanks, and similar fragments may be genuine, but if low confidence, empty competing passes, or beeps give doubt, do not present the stock phrase as known fact. Put plausible but disputed words together inside [unclear: selected wording]; if no reasonable speech survives use [unclear]. Distinguish non-speech tones with [beeps] in the review field instead of inventing speech. Callsign and local reference spelling options come only from target ASR; normalize clearly supported phonetic variants, never infer speaker identity or insert a reference unsupported by the target. Reserve inline [unclear: ...] for the exact material whose meaning is uncertain, not trivial capitalization, punctuation, contractions or numerical formatting. When needs_review is true, mark the actual disputed passage in review_transcript, with the most likely wording preserved; keep alternatives and explicit rationale. Do not use any association or neighboring words for target text."""
    else:
        system+=""" Cite local target/neighbor clip IDs in clip_ids. Historical clip IDs may also appear in clip_ids ONLY when they occur in a cited association_evidence_id for that same radio. Directory and Law 2 callsign cues are uncertain and must not be elevated to independent identity proof. Do not cite references you did not receive. Candidate evidence may remain ambiguous. A candidate or strong label is never a human confirmation."""
    p['input'][0]['content']=system;p['input'][1]['content']=old.encode(inp).decode()
    return p
def validate_citations(case,candidate,mode='association_c'):
    ctx=case['context_c' if mode=='association_c' else 'context_b']
    neighbors=case['neighbors'] if mode=='association_c' else []
    rid=str(candidate['radio_id']);local={str(case['id'])}|{str(n['id']) for n in neighbors}
    radios={str(r) for r in case['radio_ids']}|{str(r) for n in neighbors for r in n['radio_ids']}
    relevant=[e for r in ctx['radio_candidates'] if str(r['radio_id'])==rid for a in r['candidates'] for k in ('earlier','later','same_day') for e in a[k]]
    evidence={str(e['evidence_id']):e for e in relevant}
    cited={str(eid) for eid in candidate.get('association_evidence_ids',[])}
    bad_evidence=sorted(cited-set(evidence))
    # A historical reference must be linked to an actually cited evidence row for this radio.
    historical={str(i) for eid in cited if eid in evidence for i in evidence[eid].get('clip_ids',[])}
    clips={str(i) for i in candidate.get('clip_ids',[])}
    return {'invalid_radio_id':rid not in radios,'invalid_clip_ids':sorted(clips-local-historical),'invalid_association_evidence_ids':bad_evidence,'accepted_historical_clip_ids':sorted((clips-local)&historical),'local_clip_ids':sorted(clips&local)}
def apply_association(case,answer,mode):
    for a in answer['candidates']:
        audit=validate_citations(case,a,mode)
        a['original_model_confidence']=a['confidence']
        a['citation_audit']=audit
        a['invalid_source_refs']=audit['invalid_clip_ids']+audit['invalid_association_evidence_ids']
        a['invalid_radio_id']=audit['invalid_radio_id']
        if a['invalid_source_refs'] or a['invalid_radio_id'] or a['confidence'] not in CONFIDENCE or not(audit['local_clip_ids'] or a.get('association_evidence_ids')):a['confidence']='insufficient'
def apply_transcript(case,answer):
    # Preserve unmodified output for debugging. Do not manufacture settled speech.
    before={k:answer[k] for k in ('transcript','review_transcript','needs_review')}
    h=target_hints(case);search=answer['transcript'].strip();review=answer['review_transcript']
    edits=[]
    all_low=len(h['low_confidence_passes'])==3
    risky_stock=bool(STOCK.fullmatch(search)) and (all_low or bool(h['blank_passes']) or bool(h['non_speech_beep_passes']) or len(h['low_confidence_passes'])>=2)
    if risky_stock:
        answer['needs_review']=True
        if len(h['blank_passes'])>=2 and len(h['stock_phrase_passes'])==1:
            answer['transcript']='[unclear]';edits.append('isolated_stock_phrase_no_corroboration')
        if '[unclear' not in review.lower():answer['review_transcript']='[unclear: '+search+']';edits.append('stock_phrase_uncertainty')
    if all_low and not '[unclear' in answer['review_transcript'].lower():
        answer['needs_review']=True
        answer['review_transcript']='[unclear: '+search+']' if search else '[unclear]'
        edits.append('all_passes_low_confidence')
    if len(h['non_speech_beep_passes'])>=2 and (not search or BEEP.fullmatch(search)):
        answer['review_transcript']='[beeps]';answer['needs_review']=True;edits.append('probable_non_speech_tones')
        answer['transcript']='[beeps]' # Original model text is preserved in quality_audit.before.
    if answer['needs_review'] and not re.search(r'\[(?:unclear|beeps)',answer['review_transcript'],re.I):
        # If the model supplied no localized uncertainty, conservatively mark the selected
        # wording rather than inventing an exact uncertain span.
        answer['review_transcript']='[unclear: '+search+']' if search else '[unclear]'
        edits.append('missing_review_marker')
    if re.search(r'\[unclear',answer['review_transcript'],re.I):answer['needs_review']=True
    answer['quality_audit']={'before':before,'edits':edits,'target_hints':h}
def reserve(c,mode):
    max_output=800 if mode=='transcript' else 1400
    p=payload(c,mode,max_output)
    d=v3.post('/input_tokens',{k:p[k] for k in ('model','input','reasoning','text')})
    n=d.get('input_tokens')
    if type(n)!=int or not 0<n<271000:raise ValueError('Unusable token count')
    return {'counted_input_tokens':n,'input_token_margin':256,'max_output_tokens':max_output,'reserved_microdollars':((n+256)*5+1)//2+max_output*10,'payload_sha256':hashlib.sha256(old.encode(p)).hexdigest()}
def infer(c,mode,r):
    p=payload(c,mode,r['max_output_tokens'])
    if hashlib.sha256(old.encode(p)).hexdigest()!=r['payload_sha256']:raise ValueError('Unreserved payload')
    d=v3.post('',p);usage=d.get('usage',{})
    debit=old.worst_usage_cost(usage,r)
    result={'status':d.get('status'),'usage':usage,'debit':debit,'response_id':d.get('id'),'prompt_sha256':r['payload_sha256'],'version':VERSION}
    texts=[x.get('text','') for o in d.get('output',[]) for x in o.get('content',[]) if x.get('type')=='output_text']
    if d.get('status')!='completed' or len(texts)!=1:return {**result,'status':'incomplete','reason':(d.get('incomplete_details') or {}).get('reason'),'partial_output':texts}
    try:answer=json.loads(texts[0])
    except ValueError:return {**result,'status':'malformed','partial_output':texts}
    if set(answer)!=set((old.SCHEMA if mode=='transcript' else old.ASSOC_SCHEMA)['required']):return {**result,'status':'malformed'}
    if mode=='transcript':apply_transcript(c,answer)
    else:apply_association(c,answer,mode)
    return {**result,'result':answer}
def replay(s3,prefix,previous):
    rows=old.get(s3,previous+'details.json');stats=collections.Counter();output=[]
    for row in rows:
        c=row['case']
        for a in (row['results']['association_c'] or {}).get('result',{}).get('candidates',[]):
            stats['candidates']+=1;was=bool(a.get('invalid_source_refs') or a.get('invalid_radio_id'))
            audit=validate_citations(c,a)
            now=bool(audit['invalid_radio_id'] or audit['invalid_clip_ids'] or audit['invalid_association_evidence_ids'])
            if was:stats['previous_citation_rejected']+=1
            if now:stats['new_citation_rejected']+=1
            if was and not now:stats['previously_rejected_now_citation_valid']+=1
            if not was and now:stats['previously_valid_now_rejected']+=1
            output.append({'case_id':c['id'],'radio_id':a['radio_id'],'previous_confidence':a['confidence'],'previous_rejected':was,'citation_valid':not now,'audit':audit})
    if len(rows)!=400:raise ValueError('Replay cohort mismatch')
    result={'source':previous,'counts':dict(stats),'original_confidence_not_restored':True,'identity_correctness_not_measured':True}
    old.put(s3,prefix+'validation-replay.json',{'summary':result,'rows':output});print(json.dumps(result),flush=True)

def compare(s3,prefix,previous,origin):
    before=old.get(s3,previous+'details.json');after=old.get(s3,prefix+'details.json');manual=old.get(s3,origin+'independent-review-all-400.json')
    refs={r['id']:r for r in manual['rows']};prev={r['case']['id']:r for r in before}
    if set(refs)!=set(prev) or set(refs)!={r['case']['id'] for r in after}:raise ValueError('Cohort comparison mismatch')
    summary=collections.Counter();rows=[]
    for row in after:
        c=row['case'];cid=c['id'];prior=prev[cid];ref=refs[cid]['review_transcript']
        if c['audio_sha256']!=prior['case']['audio_sha256']:raise ValueError('Audio digest changed')
        o=(prior['results']['transcript'] or {}).get('result');n=(row['results']['transcript'] or {}).get('result')
        detail={'id':cid,'independent':ref,'previous':o,'new':n}
        if o and n:
            summary['paired']+=1;uncertain='[unclear' in ref.lower()
            for label,v in [('previous',o),('new',n)]:
                marker='[unclear' in v['review_transcript'].lower()
                summary[label+'_unclear_markers']+=marker;summary[label+'_needs_review']+=v['needs_review']
                summary[label+'_flag_no_marker']+=bool(v['needs_review'] and not marker)
                summary[label+'_independent_unclear_unmarked']+=bool(uncertain and not marker)
                summary[label+'_independent_unclear_stock_phrase']+=bool(uncertain and STOCK.fullmatch(v['transcript'].strip()))
            if not uncertain:
                truth=old.tokens(ref);a=old.edit_distance(truth,old.tokens(o['transcript']));b=old.edit_distance(truth,old.tokens(n['transcript']))
                summary['clear_reference_clips']+=1;summary['clear_reference_words']+=len(truth);summary['previous_clear_word_differences']+=a;summary['new_clear_word_differences']+=b
                summary['improved_clear']+=b<a;summary['deteriorated_clear']+=b>a;summary['unchanged_clear']+=b==a
                detail['word_differences']={'previous':a,'new':b}
        for label,r in [('previous',prior),('new',row)]:
            candidates=(r['results']['association_c'] or {}).get('result',{}).get('candidates',[])
            summary[label+'_association_candidates']+=len(candidates)
            summary[label+'_association_citation_rejected']+=sum(bool(a.get('invalid_source_refs') or a.get('invalid_radio_id')) for a in candidates)
            summary[label+'_association_strong']+=sum(a.get('confidence')=='strong' for a in candidates)
            detail[label+'_association_candidates']=candidates
        rows.append(detail)
    result={'counts':dict(summary),'same_frozen_clip_ids':True,'limitations':'Same cohort used to design changes; not an independent holdout. Text-only independent comparison is not audio ground truth. Citation validity is not identity accuracy.'}
    old.put(s3,prefix+'comparison-v1-v2.json',{'summary':result,'rows':rows});print(json.dumps(result),flush=True)
