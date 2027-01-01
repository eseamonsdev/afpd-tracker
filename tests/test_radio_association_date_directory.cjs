const {test}=require('node:test');const assert=require('node:assert/strict');
const {buildDirectory,lookup,compare}=require('../scripts/radio_association_date_directory.cjs');
const obs=(n,date,e,opts={})=>({officer_name:n,radio_id:'42',archive_date:date,talkgroup_number:1,evidence_id:e,reviewed:1,source_status:'Strong association',source:[{status:'confirmed',confirmed_by:'Eric',name_heard:'5J53'}],clips:[{clip_id:e,speaker_confirmed:true}],...opts});
test('bracketed dates are estimated, endpoints are confirmed, extrapolation bounded',()=>{
 const d=buildDirectory([obs('A Person','2026-10-01','a'),obs('A Person','2026-10-10','b')]);
 assert.equal(lookup(d,'radio','42','2026-10-01').relationship,'confirmed_date');
 assert.equal(lookup(d,'radio','42','2026-10-04').relationship,'between_confirmations');
 assert.equal(lookup(d,'callsign','5j53','2026-10-15').relationship,'estimated_edge');
 assert.equal(lookup(d,'radio','42','2026-10-18').name,null);
});
test('reassignment splits periods and overlap causes abstention',()=>{
 const d=buildDirectory([obs('A Person','2026-10-01','a'),obs('B Person','2026-10-05','b'),obs('A Person','2026-10-10','c')]);
 assert.equal(d.radio['42'].periods.filter(x=>x.name==='a person').length,2);
 assert.equal(lookup(d,'radio','42','2026-10-05').name,'b person');
 assert.equal(lookup(d,'radio','42','2026-10-04').name,null);
 const conflict=buildDirectory([obs('A Person','2026-10-01','a'),obs('B Person','2026-10-01','b')]);
 assert.equal(lookup(conflict,'radio','42','2026-10-01').relationship,'overlapping_assignments');
});
test('unverified source does not create an assignment; is retained as conflict',()=>{
 const d=buildDirectory([obs('A Person','2026-10-01','a'),obs('B Person','2026-10-03','b',{source:[{status:'supporting'}]})]);
 assert.equal(d.radio['42'].periods.length,1);
 assert.equal(d.radio['42'].periods[0].conflicting_evidence.length,1);
});
test('long gaps are not assumed continuous',()=>{
 const d=buildDirectory([obs('A Person','2026-08-01','a'),obs('A Person','2026-10-05','b')]);
 assert.equal(d.radio['42'].periods.length,2);assert.equal(lookup(d,'radio','42','2026-09-01').name,null);
});
test('holdout cannot create a period; cached callsign resolves with independent anchors',()=>{
 const snapshot={associations:[obs('A Person','2026-10-01','a'),obs('A Person','2026-10-10','b'),obs('A Person','2026-10-05','test',{radio_id:'99'})]};
 const cases=[{id:'test',neighbors:[]}];
 const prior={rows:[{id:'test',date:'2026-10-05',radio_id:'99',expected:'a person',predictions:{},score_vectors:{combined:{},sol:{}},raw_passes:[],evidence:[{type:'unresolved_cached_sol',name_or_callsign:'5J53',confidence:'strong',clip_ids:['test'],evidence_ids:[]}]}]};
 const r=compare(snapshot,cases,prior);
 assert.equal(r.benchmark_directory.radio['99'],undefined);
 assert.equal(r.paired.rows[0].predictions.hybrid_with_directory,'a person');
 assert.equal(r.expanded.radio.metrics.date_directory.total,3);
});
