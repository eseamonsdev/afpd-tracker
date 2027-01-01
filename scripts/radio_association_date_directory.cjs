
/* Date-aware association directory. No model calls; inferred periods are never confirmations. */
const norm=x=>String(x||'').toLowerCase().replace(/\([^)]*\)/g,' ').replace(/\b[a-z]\./g,' ').replace(/[^a-z0-9]+/g,' ').trim().replace(/\s+/g,' ');
const call=x=>{const k=norm(x).replace(/ /g,'');return /^\d+[a-z]\d+$/.test(k)?k:null};
const confirmedSource=z=>z.status==='confirmed'&&String(z.confirmed_by).toLowerCase()==='eric';
const explicit=a=>(a.source||[]).some(confirmedSource)&&(a.clips||[]).some(z=>z.speaker_confirmed);
const dateNum=d=>Date.parse(d+'T00:00:00Z')/86400000;
const dateStr=n=>new Date(n*86400000).toISOString().slice(0,10);
const validDate=d=>/^\d{4}-\d\d-\d\d$/.test(d||'')&&Number.isFinite(dateNum(d))&&dateStr(dateNum(d))===d;
const unique=x=>[...new Set(x)].sort();
const add=(m,n,w)=>{if(n&&w>0)m[n]=(m[n]||0)+w};
const pick=(m,min=0,margin=0)=>{const e=Object.entries(m).sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]));return e.length&&e[0][1]>min&&(!e[1]||e[0][1]-e[1][1]>margin)?e[0][0]:null};
const MAX_GAP=45, EDGE=7;
function observations(rows,kind){
  const out=[];
  for(const a of rows){
    if(!validDate(a.archive_date)||!a.officer_name||!a.evidence_id||!a.radio_id)continue;
    const isConfirmed=explicit(a),name=norm(a.officer_name);
    if(!name||/unresolved|unknown|not identified/.test(String(a.officer_name).toLowerCase()))continue;
    const ids=kind==='radio'?[String(a.radio_id)]:unique((a.source||[]).filter(confirmedSource).map(z=>call(z.name_heard)).filter(Boolean));
    for(const id of ids)out.push({id,name,display_name:a.officer_name,date:a.archive_date,n:dateNum(a.archive_date),confirmed:isConfirmed,reviewed:!!a.reviewed,status:a.source_status,evidence_id:a.evidence_id,clip_ids:(a.clips||[]).map(z=>z.clip_id),confirmed_clip_ids:(a.clips||[]).filter(z=>z.speaker_confirmed).map(z=>z.clip_id),talkgroup:a.talkgroup_number,radio_id:String(a.radio_id)});
  }return out;
}
function buildDirectory(rows){
  const build=kind=>{
    const groups=new Map();
    for(const o of observations(rows,kind)){if(!groups.has(o.id))groups.set(o.id,[]);groups.get(o.id).push(o)}
    const result={};
    for(const [id,all] of groups){
      const verified=all.filter(o=>o.confirmed).sort((a,b)=>a.n-b.n||a.name.localeCompare(b.name));
      const periods=[];
      for(const name of unique(verified.map(o=>o.name))){
        const own=verified.filter(o=>o.name===name);
        const other=verified.filter(o=>o.name!==name);
        const chunks=[];
        for(const o of own){
          const prev=chunks.at(-1)?.at(-1);
          if(!prev||o.n-prev.n>MAX_GAP||other.some(x=>x.n>=prev.n&&x.n<=o.n))chunks.push([o]);else chunks.at(-1).push(o);
        }
        for(const chunk of chunks){
          const first=chunk[0].n,last=chunk.at(-1).n;
          const earlier=other.filter(o=>o.n<first).map(o=>o.n),later=other.filter(o=>o.n>last).map(o=>o.n);
          const start=Math.max(first-EDGE,earlier.length?Math.max(...earlier)+1:-Infinity);
          const end=Math.min(last+EDGE,later.length?Math.min(...later)-1:Infinity);
          const dates=unique(chunk.map(o=>o.date));
          periods.push({name,display_name:chunk[0].display_name,first_confirmed_date:dateStr(first),last_confirmed_date:dateStr(last),confirmed_dates:dates,estimated_start_date:dateStr(start),estimated_end_date:dateStr(end),confidence:dates.length>1?'bracketed_with_estimated_edges':'single_observation_estimated_edges',supporting_evidence:chunk.map(o=>({date:o.date,evidence_id:o.evidence_id,clip_ids:o.confirmed_clip_ids,talkgroup:o.talkgroup,radio_id:o.radio_id})),conflicting_evidence:all.filter(o=>o.name!==name&&o.n>=start&&o.n<=end).map(o=>({name:o.name,date:o.date,evidence_id:o.evidence_id,status:o.status,explicitly_confirmed:o.confirmed,clip_ids:o.clip_ids,talkgroup:o.talkgroup,radio_id:o.radio_id}))});
        }
      }
      result[id]={periods,observations:all};
    }return result;
  };
  return {schema_version:1,scope:'AFPD project historical snapshot only; not a countywide callsign directory',settings:{max_confirmed_gap_days:MAX_GAP,estimated_edge_days:EDGE,verification:'Eric-confirmed source plus speaker-confirmed clip',unconfirmed_rows:'conflict/context only, not date anchors'},radio:build('radio'),callsign:build('callsign')};
}
function lookup(directory,kind,id,date){
  const e=directory[kind][id];if(!e)return {name:null,relationship:'no_evidence',candidates:[]};
  const candidates=e.periods.filter(p=>p.estimated_start_date<=date&&date<=p.estimated_end_date).map(p=>({...p,relationship:p.confirmed_dates.includes(date)?'confirmed_date':p.first_confirmed_date<=date&&date<=p.last_confirmed_date?'between_confirmations':'estimated_edge'}));
  const exact=candidates.filter(p=>p.relationship==='confirmed_date');
  const pool=exact.length?exact:candidates;
  const names=unique(pool.map(p=>p.name));
  if(names.length!==1)return {name:null,relationship:names.length?'overlapping_assignments':'outside_estimated_ranges',candidates};
  const p=pool.find(p=>p.name===names[0]);
  return {name:p.name,relationship:p.relationship,candidates,conflicting_evidence:p.conflicting_evidence};
}
function metric(rows,methods){
  return Object.fromEntries(methods.map(m=>{
    const verified=rows.filter(r=>r.expected),c=verified.filter(r=>r.predictions[m]===r.expected).length,w=verified.filter(r=>r.predictions[m]&&r.predictions[m]!==r.expected).length;
    return [m,{correct:c,wrong:w,abstained:verified.length-c-w,total:verified.length,precision:c+w?c/(c+w):null,coverage:verified.length?(c+w)/verified.length:null,unverified_leads:rows.filter(r=>!r.expected&&r.predictions[m]).length}];
  }));
}
function history(directory,kind,id,date){
  const all=(directory[kind][id]?.observations||[]).filter(o=>o.confirmed);
  const freq={},near={};
  const seen=new Set();for(const x of all){const k=x.name+'|'+x.date;if(!seen.has(k)){add(freq,x.name,1);seen.add(k)}near[x.name]=Math.max(near[x.name]||0,1/(1+Math.abs(x.n-dateNum(date))))}
  return {frequency:pick(freq),nearest:pick(near)};
}
function compare(snapshot,cases,prior){
  const held=new Set(cases.flatMap(c=>[c.id,...c.neighbors.map(n=>n.id)]));
  const training=snapshot.associations.filter(a=>![...(a.clips||[]),...(a.source||[])].some(z=>held.has(z.clip_id)));
  const excluded=new Set(snapshot.associations.filter(a=>!training.includes(a)).map(a=>a.evidence_id));
  const directory=buildDirectory(training);
  const lookupWeight={confirmed_date:3,between_confirmations:2.25,estimated_edge:1};
  const rows=[];
  for(const r of prior.rows){
    // Prior report has same case selection as the previous pilot, with traceable evidence IDs.
    if(r.evidence.some(e=>e.evidence_id&&excluded.has(e.evidence_id)||(e.evidence_ids||[]).some(id=>excluded.has(id))))throw new Error('Prior report contains held-out evidence');
    const rd=lookup(directory,'radio',r.radio_id,r.date),rs={...r.score_vectors.combined},sol={...r.score_vectors.sol},resolved=[];
    if(rd.name)add(rs,rd.name,lookupWeight[rd.relationship]);
    // Only resolve callsigns already tied to the transmitting clip by Sol. No target-text edits.
    for(const e of r.evidence.filter(e=>e.type==='unresolved_cached_sol')){
      const cs=call(e.name_or_callsign);if(!cs)continue;
      const match=lookup(directory,'callsign',cs,r.date);
      resolved.push({callsign:cs,...match,clip_ids:e.clip_ids,confidence:e.confidence});
      if(match.name){
        const conf={strong:3,supporting:2,candidate:1}[e.confidence]||0;
        const w=match.relationship==='estimated_edge'?conf*0.5:conf;
        sol[match.name]=Math.max(sol[match.name]||0,w);
      }
    }
    // Independently detect explicit first-person callsign identification in two raw ASR passes.
    const votes={};
    for(const p of r.raw_passes||[]){
      const m=norm(p).match(/^(?:this is|i m|it s)\s+(\d+\s*[a-z]\s*\d+)\b/);
      if(m){const c=call(m[1]);if(c)add(votes,c,1)}
    }
    const self=pick(votes,1),selfMatch=self?lookup(directory,'callsign',self,r.date):null;
    if(selfMatch?.name)add(rs,selfMatch.name,lookupWeight[selfMatch.relationship]+1);
    const blend={...rs};for(const [n,w] of Object.entries(sol))add(blend,n,1.5*w);
    const rules=pick(rs,1,0.45),ai=pick(sol,0,0);
    const conflict=rd.relationship==='overlapping_assignments'||resolved.some(x=>x.relationship==='overlapping_assignments')||selfMatch?.relationship==='overlapping_assignments';
    const predictions={...r.predictions,radio_date_directory:rd.name,combined_with_directory:conflict?null:rules,cached_sol_with_directory:conflict?null:ai,hybrid_with_directory:conflict?null:pick(blend,1.25,0.65),hybrid_agreement_with_directory:!conflict&&rules&&rules===ai?rules:null};
    rows.push({...r,predictions,directory_debug:{radio:rd,resolved_callsigns:resolved,self_callsign:selfMatch,votes,conflict,score_vectors:{rules:rs,sol,hybrid:blend}}});
  }
  // Separate date-group holdout: hide every row on the tested date across all talkgroups.
  // This is an independent directory-only evaluation, not an audio/AI comparison.
  const expanded={};
  for(const kind of ['radio','callsign']){
    const gold=new Map();
    for(const o of observations(snapshot.associations,kind).filter(o=>o.confirmed)){
      const k=o.id+'|'+o.date;if(!gold.has(k))gold.set(k,[]);gold.get(k).push(o);
    }
    const folds=new Map(),out=[];let ambiguous=0;
    for(const g of gold.values()){
      const names=unique(g.map(o=>o.name));if(names.length!==1){ambiguous++;continue}
      const {id,date}=g[0];
      if(!folds.has(date)){
        const testEvidence=new Set(snapshot.associations.filter(a=>a.archive_date===date).map(a=>a.evidence_id));
        const testClips=new Set(snapshot.associations.filter(a=>a.archive_date===date).flatMap(a=>[...(a.clips||[]),...(a.source||[])].map(z=>z.clip_id).filter(Boolean)));
        const others=snapshot.associations.filter(a=>a.archive_date!==date&&!testEvidence.has(a.evidence_id)&&![...(a.clips||[]),...(a.source||[])].some(z=>testClips.has(z.clip_id)));
        folds.set(date,{retrospective:buildDirectory(others),past:buildDirectory(others.filter(a=>a.archive_date<date))});
      }
      const f=folds.get(date),d=lookup(f.retrospective,kind,id,date),p=lookup(f.past,kind,id,date),h=history(f.retrospective,kind,id,date);
      out.push({id,date,expected:names[0],gold_evidence_ids:unique(g.map(o=>o.evidence_id)),predictions:{historical_frequency:h.frequency,historical_nearest:h.nearest,date_directory:d.name,past_only_directory:p.name},diagnostics:{retrospective:d,past_only:p}});
    }
    expanded[kind]={ambiguous_groups_excluded:ambiguous,metrics:metric(out,['historical_frequency','historical_nearest','date_directory','past_only_directory']),rows:out};
  }
  const methods=['combined_rules','cached_sol','hybrid_weighted','radio_date_directory','combined_with_directory','cached_sol_with_directory','hybrid_with_directory','hybrid_agreement_with_directory'];
  return {settings:directory.settings,scope:directory.scope,confirmed_anchor_rows:training.filter(explicit).length,excluded_source_rows:snapshot.associations.length-training.length,paired:{eligible:rows.length,verified:rows.filter(r=>r.expected).length,metrics:metric(rows,methods),rows},expanded,benchmark_directory:directory,full_directory:buildDirectory(snapshot.associations)};
}

module.exports={buildDirectory,lookup,compare};
if(require.main===module){const {snapshot,cases,prior}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));process.stdout.write(JSON.stringify(compare(snapshot,cases,prior)));}
