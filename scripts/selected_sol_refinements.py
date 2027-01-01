"""Selected Sol refinement: replayable citation checks and target-only ASR safeguards."""
import collections, copy, difflib, hashlib, json, re
import contextual_radio_reconcile_v2 as old
import association_reconcile_v3 as v3

VERSION='selected-sol-v4-holdout'
CONFIDENCE={'candidate','supporting','strong','insufficient','conflict'}
STOCK=re.compile(r"^(?:you|i|but|and|thank you(?:[.! ]+thank you)*|thanks for watching|thank you for watching|i'll see you next time|bye(?:-bye)?)[.!?\s]*$",re.I)
BEEP=re.compile(r"^(?:beep|bleep)(?:[,.!\s]+(?:beep|bleep))*[.!\s]*$",re.I)
# Parse a limited agency callsign pattern as a possible spelling, never an identity.
CALLSIGN=re.compile(r"\b(1[358]|[578])\s*[- ]?\s*(j|jay|juliet|day|g|gee)\s*[- ,]?\s*(\d{1,3})\b",re.I)
RADIO_CODE=re.compile(r"\b(?:10|ten)\s*[- ]?\s*(four|for|4|nine|9|twenty|20|eight|8|seven|7)\b|\bcode\s*[- ]?\s*(four|for|4)\b",re.I)
CODE_NUM={"four":"4","for":"4","nine":"9","twenty":"20","eight":"8","seven":"7"}
# Structured alternatives carry target-pass provenance. No neighboring/contextual speaker evidence.
OPTION={'type':'object','additionalProperties':False,'properties':{
    'wording':{'type':'string'},'source_pass':{'type':'string','enum':list(old.PASS_NAMES)},
    'source_text':{'type':'string'}},'required':['wording','source_pass','source_text']}
GROUP={'type':'object','additionalProperties':False,'properties':{
    'primary':{'type':'string'},'category':{'type':'string','enum':['name','place','business','callsign','number','radio_code','negation','wording','other']},
    'options':{'type':'array','items':OPTION}},'required':['primary','category','options']}
DISCOVERY_SCHEMA=copy.deepcopy(old.SCHEMA)
DISCOVERY_SCHEMA['properties']['alternative_groups']={'type':'array','items':GROUP}
DISCOVERY_SCHEMA['required'].append('alternative_groups')
def target_hints(case):
    passes=case['passes'];texts={k:v['text'] for k,v in passes.items()}
    hints=[]
    for name,raw in texts.items():
        for m in CALLSIGN.finditer(raw):
            marker=m[2].lower()
            choices=[m[1]+'J'+m[3]] if marker in {'j','jay','juliet','day'} else [m[1]+'J'+m[3],m[1]+'G'+m[3]]
            hints.append({'pass':name,'observed':m[0],'possible_spellings':choices,'not_identity_evidence':True})
    radio_codes=[]
    for pn,raw in texts.items():
        for m in RADIO_CODE.finditer(raw):
            value=(m[1] or m[2]).lower(); code=CODE_NUM.get(value,value)
            radio_codes.append({"pass":pn,"observed":m[0],"spelling":("10-" if m[1] else "Code ")+code})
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
                        phonetic=difflib.SequenceMatcher(None,old.sound_key(norm),old.sound_key(candidate)).ratio()
                        domain=ref.get("category") in ("officer","agency_call_sign","radio_term","location","place","business")
                        if similarity>=.83 or (domain and len(norm)>=5 and similarity>=.45 and phonetic>=.80 and old.sound_key(norm)[:1]==old.sound_key(candidate)[:1]):
                            references.append({'pass':pn,'observed':observed,'spelling':name if form==name else form,'score':round(max(similarity,.65*phonetic+.35*similarity),3),'category':ref.get('category')})
    unique={}
    for x in sorted(references,key=lambda x:-x['score']):
        unique.setdefault((x['spelling'],x['observed']),x)
    low=[k for k,v in passes.items() if v.get('low_confidence')]
    blank=[k for k,t in texts.items() if not t.strip()]
    stock=[k for k,t in texts.items() if STOCK.fullmatch(t.strip())]
    beep=[k for k,t in texts.items() if BEEP.fullmatch(t.strip())]
    return {'callsign_spellings':hints[:12],'radio_code_spellings':radio_codes[:12],'raw_supported_reference_spellings':list(unique.values())[:10],'low_confidence_passes':low,'blank_passes':blank,'stock_phrase_passes':stock,'non_speech_beep_passes':beep}
def payload(c,mode,max_output):
    p=v3.payload(c,mode,max_output)
    system=p['input'][0]['content']
    inp=json.loads(p['input'][1]['content'])
    if mode=='transcript':
        inp['target_only_quality_and_spelling_hints']=target_hints(c)
        p['text']['format']['schema']=DISCOVERY_SCHEMA
        system+=""" Prioritize meaningful domain speech, not simple majority voting when the candidate is a short stock phrase or a low-confidence ASR artifact. 'Thanks for watching', 'you', repetitive thanks, and similar fragments may be genuine, but if low confidence, empty competing passes, or beeps give doubt, do not present the stock phrase as known fact. Put plausible but disputed words together inside [unclear: selected wording]; if no reasonable speech survives use [unclear]. Distinguish non-speech tones with [beeps] in the review field instead of inventing speech. Callsign and local reference spelling options come only from target ASR; normalize clearly supported phonetic variants, never infer speaker identity or insert a reference unsupported by the target. Reserve inline [unclear: ...] for the exact material whose meaning is uncertain, not trivial capitalization, punctuation, contractions or numerical formatting. When needs_review is true, mark the actual disputed passage in review_transcript, with the most likely wording preserved; keep alternatives and explicit rationale. Do not use any association or neighboring words for target text. First produce the best primary transcript independently of the desired search coverage; do not change that choice to display an alternative. The discovery view is assembled separately. Preserve uncertain pronouns, negations, number and identifier variants. Discovery mode: list ALL meaningfully plausible competing readings in alternative_groups, even if lower confidence. Each group anchors the exact primary transcript phrase; each option includes a verbatim supporting phrase and the name of its target ASR pass. Include potential names, places, businesses, identifiers, negations and wording changes; omit mere formatting, contraction variants and implausible artifacts. Rank most likely alternative first. Use an empty array only when no meaningful competing reading is supported."""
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
    if len(h['non_speech_beep_passes'])==3 or (len(h['non_speech_beep_passes'])>=2 and (not search or BEEP.fullmatch(search) or search.lower()=='[unclear]')):
        answer['review_transcript']='[beeps]';answer['needs_review']=True;edits.append('probable_non_speech_tones')
        answer['transcript']='[beeps]' # Original model text is preserved in quality_audit.before.
    if answer['needs_review'] and not re.search(r'\[(?:unclear|beeps)',answer['review_transcript'],re.I):
        # If the model supplied no localized uncertainty, conservatively mark the selected
        # wording rather than inventing an exact uncertain span.
        answer['review_transcript']='[unclear: '+search+']' if search else '[unclear]'
        edits.append('missing_review_marker')
    if re.search(r'\[unclear',answer['review_transcript'],re.I):answer['needs_review']=True
    answer['quality_audit']={'before':before,'edits':edits,'target_hints':h}
def normalized(text):
    return ' '.join(old.tokens(text.replace('’',"'")))
def passage(needle,haystack):
    n=normalized(needle);h=normalized(haystack)
    return bool(n) and (' '+n+' ') in (' '+h+' ')
def trivial_key(text):
    x=normalized(text)
    for a,b in (("i'm","i am"),("you're","you are"),("he's","he is"),("she's","she is"),("it's","it is"),("we're","we are"),("they're","they are"),("gonna","going to"),("wanna","want to"),("can't","cannot"),("don't","do not"),("didn't","did not"),("won't","will not")):
        x=re.sub(r'(?<!\w)'+re.escape(a)+r'(?!\w)',b,x)
    return re.sub(r'[^a-z0-9]','',x)
def option_supported(case,opt,hints):
    raw=case['passes'].get(opt['source_pass'],{}).get('text','')
    source=opt['source_text'];wording=opt['wording']
    if not passage(source,raw):return False,'source_phrase_not_in_target_pass'
    if passage(wording,source):return True,'literal_target_pass'
    # Permit a spelling option only if it is phonetic/lexical, or a known
    # target-derived candidate matched to this exact quoted source.
    for h in hints['raw_supported_reference_spellings']:
        if normalized(h['spelling'])==normalized(wording) and passage(h['observed'],source):return True,'target_reference_spelling'
    for h in hints['radio_code_spellings']:
        if normalized(h['spelling'])==normalized(wording) and passage(h['observed'],source):return True,'target_radio_code_spelling'
    for h in hints['callsign_spellings']:
        if wording.upper() in h['possible_spellings'] and passage(h['observed'],source):return True,'target_callsign_spelling'
    # A direct phonetic or near-spelling alternative can be retained even if
    # there is no directory entry; the exact raw phrase remains attached.
    a=trivial_key(wording);b=trivial_key(source)
    if a and b and len(a)>=4 and .65<=len(a)/len(b)<=1.55:
        lexical=difflib.SequenceMatcher(None,a,b).ratio()
        phonetic=difflib.SequenceMatcher(None,old.sound_key(a),old.sound_key(b)).ratio()
        if lexical>=.78 or (phonetic>=.85 and lexical>=.45):return True,'target_phonetic_spelling'
    return False,'wording_not_supported_by_quoted_phrase'
def anchor_pattern(anchor):
    return re.compile(r'(?<!\w)'+re.escape(anchor)+r'(?!\w)',re.I)
def display_groups(review,groups):
    # Preserve uncertainty already in the review field. Insert groups in place
    # only if an unambiguous anchor exists; otherwise append a visibly labeled
    # alternative. Never make the alternative look like a second spoken line.
    for g in groups:
        anchor=g['primary'];options=[o['wording'] for o in g['options']]
        display=' / '.join([anchor,*options]);pattern=anchor_pattern(anchor)
        blocks=list(re.finditer(r'\[unclear:\s*([^\]]+)\]',review,re.I))
        contained=[m for m in blocks if pattern.search(m.group(1))]
        matches=list(pattern.finditer(review))
        if len(contained)==1 and len(matches)==1:
            m=contained[0]
            inside=m.group(1);new_inside=pattern.sub(display,inside,count=1)
            # Existing output may already list an alternative; dedupe exact options.
            pieces=[p.strip() for p in new_inside.split(' / ')]
            unique=list(dict.fromkeys(pieces))
            review=review[:m.start()]+'[unclear: '+' / '.join(unique)+']'+review[m.end():]
        elif len(matches)==1 and not contained:
            m=matches[0];review=review[:m.start()]+'[unclear: '+display+']'+review[m.end():]
        else:
            review+=' [alternatives for "'+anchor+'": '+' / '.join(options)+']'
    return review
def raw_alternative_groups(case,primary,hints):
    # A deterministic, target-only discovery pass; no additional paid inference.
    # Anchor each differing span to the fixed primary and keep the exact source quote.
    words=re.findall(r"[a-zA-Z0-9]+(?:['’][a-zA-Z0-9]+)?",primary)
    if not words or primary.strip().lower() in ('[unclear]','[beeps]'):return []
    pt=[w.lower().replace('’',"'") for w in words];out=[]
    if len(pt)>1 and len(set(pt))==1:return [] # ambiguous repeat alignment
    def add(anchor,wording,pn,source,category):
        if anchor and wording and (trivial_key(anchor)!=trivial_key(wording) or (category in ('callsign','radio_code') and anchor.casefold()!=wording.casefold())):
            out.append({'primary':anchor,'category':category,'options':[{'wording':wording,'source_pass':pn,'source_text':source,'method':'programmatic'}]})
    for pn,p in case['passes'].items():
        raw=p['text']
        if not raw.strip() or BEEP.fullmatch(raw.strip()) or STOCK.fullmatch(raw.strip()):continue
        spans=list(re.finditer(r"[a-zA-Z0-9]+(?:['’][a-zA-Z0-9]+)?",raw));st=[m[0].lower().replace('’',"'") for m in spans]
        if not st:continue
        matcher=difflib.SequenceMatcher(None,pt,st,autojunk=False)
        for tag,i,j,k,l in matcher.get_opcodes():
            if tag=='equal':continue
            # Only add localized variants; long divergent speech needs model judgment.
            if tag in ('delete','insert'):
                if i>0 and k>0 and pt[i-1]==st[k-1]:i-=1;k-=1
                elif j<len(pt) and l<len(st) and pt[j]==st[l]:j+=1;l+=1
            if not (0<j-i<=8 and 0<l-k<=8):continue
            anchor=' '.join(words[i:j]);source=raw[spans[k].start():spans[l-1].end()]
            category='negation' if any(w in {'not','no','never',"don't","can't","didn't","won't"} for w in pt[i:j]+st[k:l]) else 'wording'
            add(anchor,source,pn,source,category)
    # Domain spellings are searchable candidates only; anchor to observed primary words.
    for h in hints['raw_supported_reference_spellings']+hints['radio_code_spellings']:
        if passage(h['observed'],primary):
            add(h['observed'],h['spelling'],h['pass'],h['observed'],'radio_code' if h in hints['radio_code_spellings'] else ('name' if h.get('category')=='officer' else 'other'))
    for h in hints['callsign_spellings']:
        if passage(h['observed'],primary):
            for spelling in h['possible_spellings']:add(h['observed'],spelling,h['pass'],h['observed'],'callsign')
    return out
def apply_discovery(case,answer):
    raw=copy.deepcopy(answer.get('alternative_groups',[]));h=target_hints(case)
    accepted={};rejected=[];primary=answer['transcript']
    programmatic=raw_alternative_groups(case,primary,h)
    for g in raw+programmatic:
        anchor=g['primary'].strip();key=normalized(anchor)
        if not anchor or not passage(anchor,primary):
            rejected.append({'group':g,'reason':'anchor_not_in_primary_transcript'});continue
        for o in g['options']:
            wording=o['wording'].strip()
            if not wording or (trivial_key(wording)==trivial_key(anchor) and g['category'] not in ('callsign','radio_code')):
                rejected.append({'option':o,'reason':'duplicate_or_trivial'});continue
            if STOCK.fullmatch(wording) and not STOCK.fullmatch(anchor) and STOCK.fullmatch(case['passes'][o['source_pass']]['text'].strip()):
                rejected.append({'option':o,'reason':'stock_phrase_artifact'});continue
            ok,basis=option_supported(case,o,h)
            if not ok:
                rejected.append({'option':o,'reason':basis});continue
            rec=accepted.setdefault(key,{'primary':anchor,'category':g['category'],'options':[]})
            if any(trivial_key(x['wording'])==trivial_key(wording) for x in rec['options']):continue
            supporting=[pn for pn,v in case['passes'].items() if passage(wording,v['text']) and not v.get('low_confidence')]
            rec['options'].append({**o,'wording':wording,'support_basis':basis,'verified':False,'supporting_passes':supporting,'strength':'supporting' if len(supporting)>=2 or (basis in ('target_callsign_spelling','target_radio_code_spelling') and not case['passes'][o['source_pass']].get('low_confidence')) else 'candidate'})
    groups=list(accepted.values())
    for g in groups:g['options'].sort(key=lambda o:(o['strength']!='supporting',-len(o['supporting_passes']),o.get('method')=='programmatic'))
    answer['alternative_groups']=groups
    answer['searchable_alternatives']=list(dict.fromkeys(o['wording'] for g in groups for o in g['options']))
    answer['search_text']=' '.join([primary,*answer['searchable_alternatives']])
    answer['review_transcript']=display_groups(answer['review_transcript'],groups)
    answer['discovery_transcript']=answer['review_transcript']
    if groups:answer['needs_review']=True
    assert answer['transcript']==primary
    answer['alternative_audit']={'fixed_primary':primary,'programmatic_groups':programmatic,'model_groups':raw,'rejected':rejected,'accepted_option_count':sum(len(g['options']) for g in groups),'audio_verified':False}
def reserve(c,mode):
    max_output=1200 if mode=='transcript' else 1400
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
    if set(answer)!=set((DISCOVERY_SCHEMA if mode=='transcript' else old.ASSOC_SCHEMA)['required']):return {**result,'status':'malformed'}
    if mode=='transcript':
        apply_transcript(c,answer)
        apply_discovery(c,answer)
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
            groups=n.get('alternative_groups',[])
            options=n.get('searchable_alternatives',[])
            summary['new_discovery_clips_with_alternatives']+=bool(options)
            summary['new_discovery_groups']+=len(groups)
            summary['new_discovery_searchable_alternatives']+=len(options)
            summary['new_discovery_rejected_options']+=len(n.get('alternative_audit',{}).get('rejected',[]))
            summary['new_discovery_options_visible']+=sum(passage(x,n.get('discovery_transcript','')) for x in options)
            summary['new_discovery_options_searchable']+=sum(passage(x,n.get('search_text','')) for x in options)
            for g in groups:summary['new_discovery_group_'+g['category']]+=1
            for match in re.finditer(r'\[unclear:\s*([^\]]+)\]',ref,re.I):
                choices=[x.strip() for x in match.group(1).split('/') if x.strip()]
                if len(choices)<2:continue
                summary['independent_explicit_alternative_groups']+=1
                for choice in choices:
                    summary['independent_explicit_alternative_options']+=1
                    for label,v in [('previous',o),('new',n)]:
                        display=v.get('discovery_transcript',v['review_transcript'])
                        summary[label+'_independent_alternative_options_visible']+=passage(choice,display)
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
    old.put(s3,prefix+'comparison-v2-v3-discovery.json',{'summary':result,'rows':rows});print(json.dumps(result),flush=True)

