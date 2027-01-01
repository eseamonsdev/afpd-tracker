/* Read-only candidate retrieval for transcript reconciliation, not identity confirmation. */
const catalog=require('./association_official_directory.json');
const START='2026-07-01';
const norm=x=>String(x||'').toLowerCase().replace(/\([^)]*\)/g,' ').replace(/\b[a-z]\./g,' ').replace(/[^a-z0-9]+/g,' ').trim().replace(/\s+/g,' ');
const day=d=>Date.parse(d+'T00:00:00Z')/86400000;
const gap=(a,b)=>Math.abs(day(a)-day(b));
const cs=x=>{let z=norm(x).replace(/ /g,'');return /^5j\d+$/.test(z)?z:null};
const uniq=a=>[...new Set(a)];
const owner=s=>s.status==='confirmed'&&String(s.confirmed_by).toLowerCase()==='eric';
const human=a=>(a.source||[]).some(owner);
const speaker=a=>human(a)&&(a.clips||[]).some(c=>c.speaker_confirmed);
const rowsOf=(rows)=>rows.filter(a=>a.archive_date>=START&&a.radio_id&&a.officer_name&&!/unknown|unresolved|not identified/i.test(a.officer_name));
function directory(callsign,date,past=false,sources=catalog){
 if(date<START||!cs(callsign))return [];
 const old=sources.find(s=>!s.date),dated=sources.filter(s=>s.date).sort((a,b)=>a.date.localeCompare(b.date));
 const before=dated.filter(s=>s.date<=date).at(-1)||old;
 const after=past?null:dated.find(s=>s.date>=date);
 const matches=[...new Set([before,after].filter(Boolean))].flatMap(s=>s.entries.filter(e=>cs(e.callsign)===cs(callsign)).map(e=>({...e,source:s.source,observed_date:s.date,estimated_source_range:s.estimated_source_range||null})));
 const exact=matches.some(e=>e.observed_date===date),both=matches.length===2&&norm(matches[0].name)===norm(matches[1].name);
 const state=exact?'directory_snapshot_date':both?'same_assignment_on_both_boundaries':matches.length>1?'conflicting_directory_boundaries':matches.length?'single_directory_boundary_not_effective_date':'not_listed';
 return matches.map(e=>({...e,relationship:state,identity_confirmation:false}));
}
function history(rows,id,date,tg,opts={}){
 const relevant=rows.filter(a=>String(a.radio_id)===String(id)&&(!opts.past||a.archive_date<date)&&(!opts.sameTG||String(a.talkgroup_number)===String(tg))&&(!opts.confirmedOnly||human(a)));
 const by={};
 for(const a of relevant){const name=norm(a.officer_name);const g=by[name]??={name,display_name:a.officer_name,observations:[],score:0};
  g.observations.push({date:a.archive_date,talkgroup:a.talkgroup_number,evidence_id:a.evidence_id,radio_id:String(a.radio_id),status:a.source_status,owner_confirmed:human(a),speaker_confirmed:speaker(a),clip_ids:(a.clips||[]).map(c=>c.clip_id)});
 }
 for(const g of Object.values(by)){
  const strong=g.observations.filter(a=>a.owner_confirmed),dates=uniq(strong.map(a=>a.date)).sort(),near=g.observations.slice().sort((a,b)=>gap(a.date,date)-gap(b.date,date));
  const distinct=new Map();
  for(const e of g.observations){const w=(e.speaker_confirmed?4:e.owner_confirmed?3:0.5)*(String(e.talkgroup)===String(tg)?1.3:1)*Math.pow(0.5,gap(e.date,date)/30);distinct.set(e.date,Math.max(distinct.get(e.date)||0,w));}
  g.score=[...distinct.values()].reduce((a,b)=>a+b,0);
  g.confirmed_dates=dates;g.first_confirmed_date=dates[0]||null;g.last_confirmed_date=dates.at(-1)||null;
  g.nearest_before=near.filter(e=>e.date<date).slice(0,2);g.nearest_after=near.filter(e=>e.date>date).slice(0,2);
  g.same_day=near.filter(e=>e.date===date);
  g.nearby_confirmed=strong.some(e=>gap(e.date,date)<=7);
  g.other_radio_ids=uniq(rows.filter(a=>norm(a.officer_name)===g.name&&human(a)&&String(a.radio_id)!==String(id)&&(!opts.past||a.archive_date<date)).map(a=>String(a.radio_id)));
 }
 const candidates=Object.values(by).sort((a,b)=>b.score-a.score||a.name.localeCompare(b.name));
 const shared=Object.values(by).filter(g=>g.confirmed_dates.length).length>1;
 return {candidates,shared_radio:shared,identity_confirmation:false};
}
function associationContext(rows,r,opts={}){
 const h=history(rows,r.radio_id,r.date,r.talkgroup_number??r.talkgroup,opts);
 const by=new Map(h.candidates.map(a=>[a.name,{...a,signals:['historical_radio']}]));
 const add=(name,score,signal,evidence)=>{name=norm(name);if(!name)return;let g=by.get(name);if(!g){g={name,display_name:name,score:0,observations:[],signals:[],confirmed_dates:[],other_radio_ids:[]};by.set(name,g)}g.score+=score;g.signals.push(signal);(g.additional_evidence??=[]).push(evidence)};
 if(opts.hybrid){
  for(const [n,w] of Object.entries(r.score_vectors?.combined||{}))add(n,w,'existing_rules',{weight:w});
  for(const [n,w] of Object.entries(r.score_vectors?.sol||{}))add(n,1.5*w,'cached_sol',{weight:w});
 }
 if(opts.official){
  const hints=[];
  const votes={};for(const p of r.raw_passes||[]){const m=norm(p).match(/^(?:this is|i m|it s)\s+(5\s*j\s*\d+)\b/);if(m)votes[cs(m[1])]=(votes[cs(m[1])]||0)+1}
  for(const [c,v] of Object.entries(votes))if(v>=2)hints.push({callsign:c,kind:'two_pass_self_identification'});
  if(opts.hybrid)for(const e of r.evidence||[])if(e.type==='unresolved_cached_sol'&&cs(e.name_or_callsign))hints.push({callsign:cs(e.name_or_callsign),kind:'cached_sol_attribution',clip_ids:e.clip_ids,confidence:e.confidence});
  for(const hint of hints)for(const e of directory(hint.callsign,r.date,opts.past)){
   // An address to another unit is not self-identification; only explicit or cached attribution enters this path.
   add(e.name,e.relationship==='conflicting_directory_boundaries'?0.5:e.relationship==='same_assignment_on_both_boundaries'?2:1,'official_directory_candidate',{...hint,...e});
  }
 }
 const candidates=[...by.values()].sort((a,b)=>b.score-a.score||a.name.localeCompare(b.name));
 const top=candidates[0],second=candidates[1],strong=top?.observations.filter(e=>e.owner_confirmed)||[];
 const strongRank=top&&top.confirmed_dates.length>=2&&strong.some(e=>String(e.talkgroup)===String(r.talkgroup_number??r.talkgroup))&&(!second||top.score>=1.5*second.score)&&!h.shared_radio?top.name:null;
 return {...h,candidates,preferred_candidate:strongRank,context_only:true,neighbor_policy:'two preceding and two following clips for association only; never target transcript wording',identity_confirmation:false};
}
function metrics(out){let n=out.length;return {total:n,top1:out.filter(r=>r.candidates[0]===r.expected).length,top1_wrong:out.filter(r=>r.candidates.length&&r.candidates[0]!==r.expected).length,top3:out.filter(r=>r.candidates.slice(0,3).includes(r.expected)).length,any:out.filter(r=>r.candidates.includes(r.expected)).length,average_candidates:n?Math.round(out.reduce((s,r)=>s+r.candidates.length,0)/n*100)/100:0,preferred_correct:out.filter(r=>r.preferred===r.expected).length,preferred_wrong:out.filter(r=>r.preferred&&r.preferred!==r.expected).length}}
function benchmark(snapshot,cases,prior){
 const rows=rowsOf(snapshot.associations),groups=new Map();
 for(const a of rows.filter(human)){const k=[a.archive_date,a.talkgroup_number,a.radio_id].join('|');if(!groups.has(k))groups.set(k,[]);groups.get(k).push(a)}
 const gold=[...groups.values()].filter(a=>uniq(a.map(x=>norm(x.officer_name))).length===1);
 const folds=new Map(),details={},settings={same_channel_confirmed:{sameTG:true,confirmedOnly:true},cross_channel_confirmed:{confirmedOnly:true},weighted_all:{},weighted_past_only:{past:true}};
 for(const [method,opts] of Object.entries(settings)){
  details[method]=[];
  for(const group of gold){const a=group[0],date=a.archive_date;
   if(!folds.has(date)){const held=new Set(rows.filter(x=>x.archive_date===date).flatMap(x=>[...(x.clips||[]),...(x.source||[])].map(c=>c.clip_id).filter(Boolean)));folds.set(date,rows.filter(x=>x.archive_date!==date&&![...(x.clips||[]),...(x.source||[])].some(c=>held.has(c.clip_id))))}
   const c=associationContext(folds.get(date),{date,radio_id:a.radio_id,talkgroup_number:a.talkgroup_number},opts);
   details[method].push({date,radio_id:a.radio_id,talkgroup:a.talkgroup_number,expected:norm(a.officer_name),candidates:c.candidates.map(x=>x.name),preferred:c.preferred_candidate,context:c});
  }
 }
 const held=new Set(cases.flatMap(c=>[c.id,...(c.neighbors||[]).map(n=>n.id)]));
 const train=rows.filter(a=>![...(a.clips||[]),...(a.source||[])].some(z=>held.has(z.clip_id)));
 const paired={};for(const [method,opts] of Object.entries({historical:{},hybrid:{hybrid:true},hybrid_official:{hybrid:true,official:true},past_hybrid_official:{past:true,official:true}})){
  paired[method]=prior.rows.filter(r=>r.expected).map(r=>{const c=associationContext(train,r,opts);return {date:r.date,radio_id:r.radio_id,expected:r.expected,candidates:c.candidates.map(x=>x.name),preferred:c.preferred_candidate,context:c}});
 }
 const summarize=o=>Object.fromEntries(Object.entries(o).map(([m,a])=>[m,metrics(a)]));
 const fullContexts=prior.rows.map(r=>({date:r.date,radio_id:r.radio_id,case_id:r.id,context:associationContext(train,r,{hybrid:true,official:true})}));
 return {source_count:rows.length,owner_gold_groups:gold.length,ambiguous_gold_groups:groups.size-gold.length,paired_count:prior.rows.length,group_metrics:summarize(details),law2_metrics:summarize(Object.fromEntries(Object.entries(details).map(([m,a])=>[m,a.filter(x=>String(x.talkgroup)==='5922')]))),paired_metrics:summarize(paired),details,paired,fullContexts};
}
module.exports={directory,history,associationContext,benchmark,metrics};
if(require.main===module){const {snapshot,cases,prior}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));process.stdout.write(JSON.stringify(benchmark(snapshot,cases,prior)))}
