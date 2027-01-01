const {test}=require('node:test');const assert=require('node:assert/strict');
const {benchmark}=require('../scripts/radio_association_benchmark.cjs');
function fixture(){
  const snapshot={associations:[{evidence_id:'heldout',archive_date:'2026-11-01',talkgroup_number:1,radio_id:'2',officer_name:'Example Officer',source:[{status:'confirmed',confirmed_by:'Eric'}],clips:[{clip_id:'response',speaker_confirmed:true}]}]};
  const passes={original:'Hey Officer, are you there?',filtered:'Hey Officer, are you there?',context:'Hey Officer, are you there?'};
  const c={id:'request',date:'2026-11-01',talkgroup:1,radio_ids:['1'],passes,neighbors:[{id:'response',offset_seconds:5,radio_ids:['2'],passes:{original:'Yeah, I am here',filtered:'Yeah, I am here',context:'Yeah, I am here'}}],
    references:[{category:'officer',name:'Example Officer',spoken_forms:['Officer']}],associations:[{radio_id:'2',officer:'Example Officer',date:'2026-10-30',days_from_target:-2,status:'Strong association',evidence_reviewed:true,talkgroup:1,evidence_id:'old',name_or_callsign_forms:[]}]};
  const score={per_clip:[{id:'request',association_analysis:{candidates:[{radio_id:'2',name_or_callsign:'Example Officer',role:'responding transmitter',confidence:'supporting',clip_ids:['response'],association_evidence_ids:['old']}]}}]};
  return {snapshot,cases:[c],score};
}
test('addressed speaker is respondent, not sender; hybrid and history work',()=>{const f=fixture();const r=benchmark(f.snapshot,f.cases,f.score);assert.equal(r.verified_clips,1);assert.equal(r.metrics.direct_response_consensus.correct,1);assert.equal(r.metrics.hybrid_weighted.correct,1);assert.equal(r.rows.find(x=>x.id==='request').predictions.direct_response_consensus,null)});
test('held-out evidence fails closed',()=>{const f=fixture();f.cases[0].associations[0].evidence_id='heldout';assert.throws(()=>benchmark(f.snapshot,f.cases,f.score),/No independently verified/)});
test('third party mention does not turn into direct address',()=>{const f=fixture();f.cases[0].passes={original:'I spoke with Officer',filtered:'I spoke with Officer',context:'I spoke with Officer'};const r=benchmark(f.snapshot,f.cases,f.score);assert.equal(r.metrics.direct_response_consensus.abstained,1)});
