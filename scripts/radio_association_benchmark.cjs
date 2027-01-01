
// Radio association comparison: no network or model calls; all predictions are leads.
function benchmark(snapshot,cases,score) {
  const norm=x=>String(x||'').toLowerCase().replace(/\([^)]*\)/g,' ').replace(/\b[a-z]\./g,' ').replace(/[^a-z0-9]+/g,' ').trim().replace(/\s+/g,' ');
  const call=x=>/^(\d+[a-z]\d+)$/.test(norm(x).replace(/ /g,''));
  const key=x=>call(x)?norm(x).replace(/ /g,''):norm(x);
  const entries=m=>Object.entries(m).sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]));
  const add=(m,n,w)=>{if(n&&w>0)m[n]=(m[n]||0)+w};
  const pick=(m,min=0,margin=0)=>{const a=entries(m);return a.length&&a[0][1]>min&&(!a[1]||a[0][1]-a[1][1]>margin)?a[0][0]:null};
  const textPasses=t=>Object.values(t.passes||{}).map(x=>typeof x==='string'?x:x.text||'').filter(Boolean);
  const explicit=a=>a.source?.some(x=>x.status==='confirmed'&&String(x.confirmed_by).toLowerCase()==='eric');
  const gold=new Map();
  for(const a of snapshot.associations) if(explicit(a)) for(const z of a.clips||[]) if(z.speaker_confirmed){
    const id=[z.clip_id,a.archive_date,a.talkgroup_number,a.radio_id].join('|');
    if(!gold.has(id))gold.set(id,new Set());gold.get(id).add(key(a.officer_name));
  }
  const aiById=new Map(score.per_clip.map(x=>[x.id,x.association_analysis]));
  const methods=['history_frequency','history_nearest','history_weighted','direct_response_1pass','direct_response_consensus','callsign_self_id','temporal_response','combined_rules','cached_sol','hybrid_agreement','hybrid_weighted'];
  const chosen=new Map(); let leakExcluded=0,conflictingGold=0;
  for(const c of cases){
    const ts=[{id:c.id,offset_seconds:0,radio_ids:c.radio_ids,passes:c.passes},...c.neighbors].sort((a,b)=>a.offset_seconds-b.offset_seconds||a.id.localeCompare(b.id));
    const ids=new Set(ts.map(t=>t.id));const forbidden=new Set(snapshot.associations.filter(a=>(a.clips||[]).some(z=>ids.has(z.clip_id))).map(a=>a.evidence_id));
    const history=c.associations||[];
    if(history.some(a=>forbidden.has(a.evidence_id))){leakExcluded++;continue}
    // Only input-side names and aliases. Never use gold to interpret a prediction.
    const aliases=new Map();
    const alias=(form,name)=>{const f=key(form);if(!f||f.length<3||/unresolved|unknown|not identified/.test(f))return;if(!aliases.has(f))aliases.set(f,new Set());aliases.get(f).add(name)};
    const register=(n,forms)=>{const name=key(n);if(!name)return;alias(n,name);const words=name.split(' ');if(words.length>1){alias(words[0],name);alias(words.at(-1),name)}for(const f of forms)alias(f,name)};
    for(const a of history)register(a.officer,(a.name_or_callsign_forms||[]).map(f=>f.form));
    for(const a of c.references||[])if(a.category==='officer')register(a.name,a.spoken_forms||[]);
    const resolve=x=>{const k=key(x),s=aliases.get(k);return s?.size===1?[...s][0]:null};
    // A full name is allowed even when a less specific alias is ambiguous.
    const aliasList=[...aliases].filter(([f,s])=>s.size===1).sort((a,b)=>b[0].length-a[0].length);
    function address(p) {
      const clean=norm(p); const pref=clean.replace(/^(hey|yo|sergeant|sarge|officer|lieutenant|lt)\s+/,'');
      for(const [f,s] of aliasList) {
        const pattern=f.replace(/ /g,'\\s+');
        const m=pref.match(new RegExp('^'+pattern+'(?:\\s|$)'));
        if(!m)continue;
        const after=pref.slice(m[0].length);
        const explicitPrefix=clean!==pref||new RegExp('^\\s*'+pattern+'\\s*[,?]','i').test(p);
        const directed=/^(you|are you|can you|could you|will you|do you|where|what|did you|would you|i need you|go|come|copy|go ahead)\b/.test(after);
        if((explicitPrefix||directed)&&!/^and\b/.test(after))return {name:[...s][0],form:f,kind:call(f)?'callsign':'name'};
      }return null;
    }
    function self(p){
      const n=norm(p);
      for(const [f,s] of aliasList)if(call(f)){
        const pat=f.split('').join('\\s*');
        if(new RegExp('^(?:(?:this is|it s|i m)\\s+)?'+pat+'(?:\\s+(?:to dispatch|show me|can you show me|i am|i m|copy|en route|on scene|traffic|negative|affirmative)\\b|$)').test(n))return {name:[...s][0],form:f};
      }return null;
    }
    function vote(pass,fn,min){const m={};const forms={};for(const p of pass){const a=fn(p);if(a){add(m,a.name,1);forms[a.name]=a.form}}const winner=pick(m,min-1,0);return winner?{name:winner,passes:m[winner],form:forms[winner]}:null}
    for(let i=0;i<ts.length;i++){
      const t=ts[i];if(t.radio_ids.length!==1)continue;const rid=String(t.radio_ids[0]),id=[t.id,c.date,c.talkgroup,rid].join('|');
      const expected=gold.get(id);if(expected?.size>1){conflictingGold++;continue}
      const frequency={},nearest={},weighted={},direct1={},direct2={},selfId={},temporal={},sol={},combined={},hybrid={};
      const hist=history.filter(a=>String(a.radio_id)===rid);
      const dayBest=new Map();
      const evidence=[];
      for(const a of hist){const n=key(a.officer),d=Math.abs(a.days_from_target),status=String(a.status).toLowerCase();
        const strength=status.includes('confirmed')?4:status.includes('strong')?2:1;
        const w=(strength+(a.evidence_reviewed?1:0))*(String(a.talkgroup)===String(c.talkgroup)?1.25:1)/(1+d/14);
        const k=n+'|'+a.date;const old=dayBest.get(k);if(!old||w>old.w)dayBest.set(k,{n,d,w,e:a.evidence_id});
        evidence.push({type:'historical',name:n,date:a.date,evidence_id:a.evidence_id,weight:w});
      }
      for(const a of dayBest.values()){add(frequency,a.n,1);nearest[a.n]=Math.max(nearest[a.n]||0,1/(1+a.d));add(weighted,a.n,a.w)}
      const p=textPasses(t);
      const selfVote=vote(p,self,2);if(selfVote){add(selfId,selfVote.name,1);evidence.push({type:'self_callsign',clip_id:t.id,...selfVote})}
      // An addressed name belongs to the potential respondent, never the sender.
      for(let j=Math.max(0,i-2);j<i;j++){
        const u=ts[j],delta=t.offset_seconds-u.offset_seconds;
        if(delta<=0||delta>20||u.radio_ids.length!==1||String(u.radio_ids[0])===rid)continue;
        // Avoid attributing the first address to a later unrelated reply: no intervening other radio.
        if(ts.slice(j+1,i).some(z=>z.radio_ids.length!==1||String(z.radio_ids[0])!==rid))continue;
        const src=textPasses(u),one=vote(src,address,1),two=vote(src,address,2);
        if(i===j+1&&delta<=15&&one)add(direct1,one.name,1);
        if(i===j+1&&delta<=15&&two)add(direct2,two.name,1);
        if(two){
          const acknowledgment=p.some(x=>/^(yeah|yep|yes|no|negative|affirmative|copy|10[ -]?4|i |we |okay|ok)\b/i.test(x.trim()));
          const w=(1+Number(acknowledgment))*(20-delta)/20;
          add(temporal,two.name,w);
          evidence.push({type:'directed_response',source_clip:u.id,response_clip:t.id,seconds:delta,acknowledgment,...two,weight:w});
        }
      }
      const hmax=Math.max(0,...Object.values(weighted));for(const [n,w] of Object.entries(weighted))add(combined,n,2*w/hmax);
      for(const [n,w] of Object.entries(temporal))add(combined,n,2.5*w);
      for(const [n,w] of Object.entries(selfId))add(combined,n,4*w);
      for(const a of aiById.get(c.id)?.candidates||[]){
        if(String(a.radio_id)!==rid||!a.clip_ids?.includes(t.id)||a.invalid_radio_id||a.invalid_source_refs?.length||a.association_evidence_ids?.some(e=>forbidden.has(e)))continue;
        const conf={candidate:1,supporting:2,strong:3}[a.confidence];if(!conf)continue;
        if(!/speaker|transmit|respond|operator|addressee|addressed|recipient|field unit/i.test(a.role||''))continue;
        const n=resolve(a.name_or_callsign)||resolve(String(a.name_or_callsign).split(/[(/]/)[0])||(!call(a.name_or_callsign)?key(a.name_or_callsign):null);
        if(!n)evidence.push({type:'unresolved_cached_sol',name_or_callsign:a.name_or_callsign,clip_ids:a.clip_ids,evidence_ids:a.association_evidence_ids,confidence:a.confidence,role:a.role,rationale:a.rationale,conflicts:a.conflicts});
        if(n){sol[n]=Math.max(sol[n]||0,conf);evidence.push({type:'cached_sol',name:n,clip_ids:a.clip_ids,evidence_ids:a.association_evidence_ids,confidence:a.confidence,role:a.role,rationale:a.rationale,conflicts:a.conflicts})}
      }
      for(const [n,w] of Object.entries(combined))add(hybrid,n,w);
      for(const [n,w] of Object.entries(sol))add(hybrid,n,1.5*w);
      const rule=pick(combined,1,0.45),ai=pick(sol,0,0);
      const predictions={history_frequency:pick(frequency,0,0),history_nearest:pick(nearest,0,0),history_weighted:pick(weighted,0,0),direct_response_1pass:pick(direct1),direct_response_consensus:pick(direct2),callsign_self_id:pick(selfId),temporal_response:pick(temporal),combined_rules:rule,cached_sol:ai,hybrid_agreement:rule&&ai===rule?rule:null,hybrid_weighted:pick(hybrid,1.25,0.65)};
      const rank=[Math.abs(t.offset_seconds),c.id];const prev=chosen.get(id);
      if(prev&&(prev.rank[0]<rank[0]||prev.rank[0]===rank[0]&&prev.rank[1]<=rank[1]))continue;
      chosen.set(id,{id:t.id,case_id:c.id,date:c.date,talkgroup:c.talkgroup,radio_id:rid,rank,expected:expected?[...expected][0]:null,predictions,evidence,score_vectors:{frequency,nearest,weighted,direct1,direct2,selfId,temporal,combined,sol,hybrid},raw_passes:p});
    }
  }
  const rows=[...chosen.values()],verified=rows.filter(r=>r.expected);
  if(!verified.length)throw new Error('No independently verified matching clips');
  const metrics={};
  for(const method of methods){
    const correct=verified.filter(r=>r.predictions[method]===r.expected).length;
    const wrong=verified.filter(r=>r.predictions[method]&&r.predictions[method]!==r.expected).length;
    metrics[method]={correct,wrong,abstained:verified.length-correct-wrong,total:verified.length,precision:correct+wrong?correct/(correct+wrong):null,coverage:(correct+wrong)/verified.length,unverified_leads:rows.filter(r=>!r.expected&&r.predictions[method]).length};
  }
  return {source_cases:cases.length,eligible_unique_clips:rows.length,verified_clips:verified.length,verified_radio_dates:new Set(verified.map(r=>r.radio_id+'|'+r.date)).size,leak_excluded_cases:leakExcluded,conflicting_gold_occurrences:conflictingGold,metrics,rows};
}

module.exports={benchmark};
if(require.main===module){const {snapshot,cases,score}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));process.stdout.write(JSON.stringify(benchmark(snapshot,cases,score)));}
