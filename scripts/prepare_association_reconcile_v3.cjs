const {associationContext,directory}=require('./radio_association_context_v3.cjs');
const fs=require('node:fs');
function build(snapshot,cases){
 const held=new Set(cases.flatMap(c=>[c.id,...(c.neighbors||[]).map(n=>n.id)]));
 const rows=snapshot.associations.filter(a=>a.archive_date>='2026-07-01'&&![...(a.clips||[]),...(a.source||[])].some(z=>held.has(z.clip_id)));
 function ctx(c,neighbors){
  const ids=[...new Set([...c.radio_ids,...neighbors.flatMap(n=>n.radio_ids)])];
  const radio=ids.map(id=>{
   const context=associationContext(rows,{date:c.date,radio_id:id,talkgroup:c.talkgroup},{});
   return {radio_id:id,shared_radio:context.shared_radio,preferred_candidate:context.preferred_candidate,candidates:context.candidates.map(x=>({
    name:x.display_name,score:Math.round(x.score*100)/100,first_confirmed_date:x.first_confirmed_date,last_confirmed_date:x.last_confirmed_date,confirmed_dates:x.confirmed_dates,
    other_radio_ids:x.other_radio_ids,earlier:x.nearest_before,later:x.nearest_after,same_day:x.same_day.slice(0,2)
   }))};
  });
  const raw=Object.values(c.passes).map(p=>p.text).concat(neighbors.flatMap(n=>Object.values(n.passes||{}))).join(' ');
  const signs=[...new Set([...raw.matchAll(/\b5\s*[- ]?j\s*[- ]?(\d{1,3})\b/gi)].map(m=>'5j'+m[1]))];
  return {radio_candidates:radio,directory_callsign_candidates:signs.map(callsign=>({callsign,assignments:directory(callsign,c.date)}))};
 }
 return cases.map(c=>({id:c.id,without_neighbors:ctx(c,[]),with_neighbors:ctx(c,c.neighbors||[])}));
}
module.exports={build};
if(require.main===module){let {snapshot,cases}=JSON.parse(fs.readFileSync(0,'utf8'));process.stdout.write(JSON.stringify(build(snapshot,cases)))}
