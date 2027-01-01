"""Offline replay of the discovery layer; no model calls or production writes."""
import argparse, collections, copy, json, pathlib, sys
import selected_sol_refinements as v5
import contextual_radio_reconcile_v2 as old

def compact(row):
    t=row['results']['transcript']['result']
    c=row['case']
    return {'case':{k:c[k] for k in ('id','talkgroup','passes','references')},
            'before':t['quality_audit']['before'],'primary':t['transcript'],
            'old_review':t['review_transcript'],'old_groups':t['alternative_groups'],
            'old_alts':t['searchable_alternatives'],'model_groups':t['alternative_audit']['model_groups']}

def replay_rows(rows):
    counts=collections.Counter(); strata=collections.defaultdict(collections.Counter); results=[]
    for row in rows:
        if 'results' in row:row=compact(row)
        case=row['case'];a=copy.deepcopy(row['before']);a['alternative_groups']=copy.deepcopy(row['model_groups'])
        v5.apply_transcript(case,a)
        if a['transcript']!=row['primary']:raise ValueError('Replay would alter fixed primary '+case['id'])
        v5.apply_discovery(case,a)
        if a['transcript']!=row['primary']:raise ValueError('Discovery altered primary '+case['id'])
        st=strata['primary_channels' if case['talkgroup'] in (5922,6001,6036) else 'cross_channel']
        old_opts=row['old_alts'];new_opts=a['searchable_alternatives']
        # Exact target readings remain searchable unless a consolidated or normalized
        # spelling is already in the ordinary search text.
        old_literal=[o['wording'] for g in row['old_groups'] for o in g['options'] if o['support_basis']=='literal_target_pass']
        def retained(o):
            return v5.passage(o,a['search_text']) or any(v5.display_key(o)==v5.display_key(v) for v in [a['transcript'],*new_opts,*a['normalized_search_aliases']])
        metrics={'clips':1,'primary_unchanged':1,'v4_alternatives':len(old_opts),'v5_alternatives':len(new_opts),
                 'v4_clips_with_alternatives':bool(old_opts),'v5_clips_with_alternatives':bool(new_opts),
                 'v5_optional_leads':len(a['phonetic_leads']),'v5_search_aliases':len(a['normalized_search_aliases']),
                 'v5_clips_with_optional_leads':bool(a['phonetic_leads']),
                 'old_literal_options':len(old_literal),'old_literal_options_retained_or_normalized':sum(retained(o) for o in old_literal),
                 'missing_display':sum(not v5.passage(o,a['discovery_transcript']) for o in new_opts),
                 'missing_search':sum(not v5.passage(o,a['search_text']) for o in new_opts),
                 'missing_review_marker':bool(a['needs_review'] and not __import__('re').search(r'\[(?:unclear|beeps)',a['review_transcript'],__import__('re').I)),
                 'v4_reference_options':sum(o['support_basis']=='target_reference_spelling' for g in row['old_groups'] for o in g['options']),
                 'v5_reference_options':sum(o['support_basis'].startswith('target_reference_spelling') for g in a['alternative_groups'] for o in g['options'])}
        counts.update(metrics);st.update(metrics)
        results.append({'id':case['id'],'talkgroup':case['talkgroup'],'fixed_primary':a['transcript'],
                        'before_review':row['old_review'],'after_review':a['review_transcript'],
                        'before_alternatives':old_opts,'after_alternatives':new_opts,
                        'search_text':a['search_text'],'phonetic_leads':a['phonetic_leads'],
                        'normalized_search_aliases':a['normalized_search_aliases'],'after_groups':a['alternative_groups'],
                        'old_literal_not_retained_exact_or_normalized':[o for o in old_literal if not retained(o)],
                        'audit':a['alternative_audit']})
    return {'version':v5.VERSION,'source':'53177263288-1','counts':dict(counts),'strata':{k:dict(v) for k,v in strata.items()},'no_api_calls':True,'audio_verified':False,'rows':results}

def main():
    p=argparse.ArgumentParser();p.add_argument('--input',nargs='+',required=True);p.add_argument('--output',required=True);args=p.parse_args()
    rows=[]
    for path in args.input:rows+=json.loads(pathlib.Path(path).read_text())
    if len(rows)!=400 or len({(r.get('case') or {})['id'] for r in rows})!=400:raise ValueError('Expected 400 unique holdout clips')
    result=replay_rows(rows)
    pathlib.Path(args.output).write_text(json.dumps(result,ensure_ascii=False))
    print(json.dumps({k:v for k,v in result.items() if k!='rows'},indent=2))
if __name__=='__main__':main()
