import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {withProfileRadioIdentifiers} from '../lib/profile-radio-identifiers.js';
import {compileOfficerAssociations} from '../lib/build-officer-associations.js';
import {readCsv} from '../lib/data/read-csv.js';

test('profiles receive a stable ID tab and shared radio view without changing manual identifiers',()=>{
 const page={id:'page',type:'officer-page',url:'/officers/one/',sections:[{id:'overview',title:'Overview'},{id:'employment',title:'Employment'}],observed_officer_ids:[{type:'call-sign',id:'5J42'},{type:'ucjis-user-id',id:'ACCOUNT'}]};
 const radio=[{radio_id:'123',evidence_days:2}];
 const result=withProfileRadioIdentifiers(page,{one:radio});
 assert.equal(result.radio_identifiers,radio);
 assert.deepEqual(result.sections.map(s=>s.id),['overview','observed-agency-ids','employment']);
 assert.deepEqual(result.observed_officer_ids,page.observed_officer_ids);
 assert.equal(page.sections.length,2);
 assert.equal(withProfileRadioIdentifiers(result,{one:radio}).sections.length,3);
 assert.equal(withProfileRadioIdentifiers(page,{}).sections.length,2);
 const directory={one:[{call_sign:'5J42',assignment:'Officer One',sources:[]}]};
 const directoryOnly=withProfileRadioIdentifiers(page,{},directory);
 assert.equal(directoryOnly.call_sign_assignments,directory.one);
 assert.deepEqual(directoryOnly.sections.map(s=>s.id),['overview','observed-agency-ids','employment']);
 assert.equal(withProfileRadioIdentifiers({...page,type:'civilian-employee-page'},{one:radio}).radio_identifiers,undefined);
});

test('profiles with only unclassified affidavit identifiers do not keep an empty IDs tab',()=>{
 const page={type:'officer-page',url:'/officers/one/',sections:[{id:'overview'},{id:'observed-agency-ids'}],observed_officer_ids:[{type:'ucjis-user-id',id:'UNCLASSIFIED'}]};
 assert.deepEqual(withProfileRadioIdentifiers(page,{}).sections.map(s=>s.id),['overview']);
 assert.deepEqual(withProfileRadioIdentifiers(page,{},{one:[{call_sign:'5J42'}]}).sections.map(s=>s.id),['overview','observed-agency-ids']);
 assert.deepEqual(withProfileRadioIdentifiers(page,{one:[{radio_id:'123'}]}).sections.map(s=>s.id),['overview','observed-agency-ids']);
 assert.equal(page.sections.length,2);
});

test('compiler profiles apply the same excluded evidence, dates and source notes as radio labels and CSVs',()=>{
 const row=(id,date,extra={})=>({record_id:id,date,officer_id:'one',radio_id:'123',talkgroup:6001,clips:[1,2],evidence:'Cue and reply',status:'confirmed',confirmed_by:'Eric',...extra});
 const source={schema_version:1,officers:{one:{name:'One'}},associations:[row('a','2026-10-01'),row('b','2026-10-01',{clips:[2,3],talkgroup:5922}),row('excluded','2026-10-02',{confirmed_by:null}),row('old','2026-10-03',{confirmed_by:null})],context_review_exclusions:{records:{excluded:{reason:'Wrong person'}}},owner_evidence_reviews:{one:{active_record_ids:['a','b','excluded']}}};
 const result=compileOfficerAssociations(source),profile=result.labels.profiles.one[0];
 assert.equal(profile.evidence_days,1);assert.deepEqual(profile.evidence_dates,['2026-10-01']);
 assert.equal(profile.evidence.length,2);assert.equal(profile.evidence.find(d=>d.talkgroup===5922).url,'/police-radio/?talkgroup=5922&date=2026-10-01');
 assert.ok(profile.evidence.every(d=>d.records.every(r=>!['excluded','old'].includes(r.record_id))));
 assert.equal(result.labels.days['2026-10-01']['123'][0].evidence_days,profile.evidence_days);
 assert.equal(result.labels.days['2026-10-02'],undefined);assert.equal(result.labels.days['2026-10-03'],undefined);
});

test('every built profile table matches shared summary rows and supports archive links',()=>{
 const shared=JSON.parse(fs.readFileSync('public/records/openmhz/officer-associations.json'));
 const csv=readCsv('openmhz/afpd-radio-officer-ids.csv');let checked=0;
 for(const file of fs.readdirSync('data/entities/pages/officer-pages')) {
  const page=JSON.parse(fs.readFileSync(`data/entities/pages/officer-pages/${file}`)).entities[0];
  const slug=/^\/officers\/([^/]+)\/$/.exec(page.url)?.[1],radios=shared.profiles[slug]??[];
  if(!radios.length)continue;
  const html=fs.readFileSync(`public${page.url}index.html`,'utf8');
  const table=html.match(/aria-label="Radio ID observations and supporting evidence"[\s\S]*?<tbody>([\s\S]*?)<\/tbody>/);
  assert.ok(table,slug);checked++;
  const ids=[...table[1].matchAll(/<th scope="row"><code>([^<]+)<\/code>/g)].map(m=>m[1]);
  assert.deepEqual(ids,radios.map(r=>r.radio_id),slug);
  for(const radio of radios) {
   const row=csv.rows.find(r=>r[8]===slug&&r[2]===radio.radio_id);
   assert.equal(Number(row[3]),radio.evidence_days);assert.equal(row[5],radio.evidence_dates.join('; '));assert.equal(row[4],radio.status_label);
   assert.ok(radio.evidence.every(day=>day.records.length));
  }
 }
 assert.ok(checked>0);
 const mason=fs.readFileSync('public/officers/brandon-k-mason/index.html','utf8');
 assert.ok(mason.includes('Observed Officer IDs'));assert.ok(mason.includes('/police-radio/?date=2026-10-28'));
 assert.ok(!mason.includes('officer-association-review.html'));
 assert.ok(!mason.includes('<time datetime="2026-10-23">'));
});

test('all twelve profile radio observations survive in canonical evidence and manual radio arrays are removed',()=>{
 const source=JSON.parse(fs.readFileSync('data/officer-association-evidence.json'));
 const migrated=source.associations.filter(r=>r.source==='migrated_profile_radio_evidence');
 assert.equal(migrated.length,12);
 for(const row of migrated) {
  const original=row.provenance.original_observation;
  assert.equal(row.evidence,original.evidence);assert.equal(row.source_url,original.url);assert.equal(row.radio_id,original.id);
 }
 const indirect=migrated.find(r=>r.officer_id==='diego-o-garcia'&&r.radio_id==='14590089');
 assert.equal(indirect.status,'supporting');assert.equal(indirect.confirmed_by,null);
 for(const file of fs.readdirSync('data/entities/people/officers')) {
  const officer=JSON.parse(fs.readFileSync(`data/entities/people/officers/${file}`)).entities[0];
  assert.ok(!(officer.observed_officer_ids??[]).some(row=>row.type==='radio-id'),file);
 }
});

test('POST identifiers alone keep the observed IDs section visible',()=>{
 const page={type:'officer-page',url:'/officers/example/',sections:[{id:'overview'}],post_identifiers:[{id:'5354-5304'}]};
 const result=withProfileRadioIdentifiers(page,{});
 assert.deepEqual(result.sections.map(section=>section.id),['overview','observed-agency-ids']);
 assert.deepEqual(result.post_identifiers,page.post_identifiers);
 assert.equal(withProfileRadioIdentifiers(result,{}).sections.length,2);
});

test('Hager POST ID includes both linked sources in the built identifiers panel',()=>{
 const html=fs.readFileSync('public/officers/jacob-w-hager/index.html','utf8');
 const panel=html.match(/id="identifier-panel-post-id"[\s\S]*?<\/section>/)?.[0];
 assert.ok(panel);
 assert.match(panel,/<code>5354-5304<\/code>/);
 assert.match(panel,/href="https:\/\/national.cpdp.co\/officers\/utah\/utah_5354-5304\/hager-jacob"/);
 assert.match(panel,/href="\/records\/utah-post\/jacob-w-hager-training-history-report-redacted.pdf"/);
 assert.ok(!panel.includes('href=""'));
});

test('every National Police Index officer profile renders its matching POST ID and source',()=>{
 const sources=JSON.parse(fs.readFileSync('data/sources/external/national-police-index.json')).resources;
 const people=new Map(fs.readdirSync('data/entities/people/officers').flatMap(file=>JSON.parse(fs.readFileSync(`data/entities/people/officers/${file}`)).entities).map(person=>[person.id,person]));
 const seen=new Set();
 for(const file of fs.readdirSync('data/entities/pages/officer-pages')) {
  const page=JSON.parse(fs.readFileSync(`data/entities/pages/officer-pages/${file}`)).entities[0];
  const person=people.get(page.name?.$ref);
  const references=JSON.stringify([page,person]);
  for(const source of sources.filter(source=>references.includes(`"$ref":"${source.id}"`))) {
   const id=/\/utah_(\d{4}-\d{4})\//.exec(source.url)?.[1];
   assert.ok(id,source.id);
   const identifier=page.post_identifiers.find(row=>row.id===id);
   assert.ok(identifier,page.url);
   assert.ok(identifier.sources.some(row=>row.$ref===source.id),page.url);
   const html=fs.readFileSync(`public${page.url}index.html`,'utf8');
   const panel=html.match(/id="identifier-panel-post-id"[\s\S]*?<\/section>/)?.[0];
   assert.ok(panel,page.url);
   assert.ok(panel.includes(`<code>${id}</code>`),page.url);
   assert.ok(panel.includes(`href="${source.url}"`),page.url);
   assert.ok(panel.includes('Peace Officer Standards and Training'),page.url);
   seen.add(source.id);
  }
 }
 assert.equal(seen.size,sources.length);
});
