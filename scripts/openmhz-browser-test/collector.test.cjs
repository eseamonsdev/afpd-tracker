const test=require('node:test'),assert=require('node:assert/strict');
const {midnight,nextDate,validateDate}=require('./collect-openmhz.cjs');
const {sourceIds,compare}=require('./audit-talkgroups.cjs');
test('Mountain midnight covers DST days correctly',()=>{assert.equal(midnight('2026-03-09')-midnight('2026-03-08'),23*3600000);assert.equal(midnight('2025-11-03')-midnight('2025-11-02'),25*3600000);assert.equal(midnight('2026-10-30'),Date.parse('2026-10-30T06:00:00Z'));assert.equal(nextDate('2026-12-31'),'2027-01-01')});
test('calendar validation rejects normalized and malformed dates',()=>{for(const d of ['2026-02-30','bad','2026-13-01'])assert.throws(()=>validateDate(d));assert.equal(validateDate('2026-10-29'),'2026-10-29')});
test('every source entry is compared with exact matching and placeholders excluded',()=>{const c={_id:'call',time:'2026-10-29T12:00:00Z',srcList:[{src:14570735,pos:0},{src:13230584,pos:2.16},{src:0,pos:4}],radio_ids:['13230584','-1']};assert.deepEqual(sourceIds(c),['14570735','13230584']);const r=compare([c],new Set(['13230584','0']));assert.equal(r.matching_calls,1);assert.deepEqual(r.distinct_matching_ids,['13230584']);assert.equal(compare([c],new Set(['1323058'])).matching_calls,0)});

const {openSession}=require('./browser-session.cjs');
function browserMock(){
 const calls=[];
 const page={isClosed:()=>false,close:async()=>calls.push('page.close')};
 const context={newPage:async()=>{calls.push('newPage');return page},close:async()=>{throw Error('Must not close shared context')}};
 const browser={contexts:()=>[context],newContext:async options=>{calls.push(['newContext',options]);return context},close:async()=>calls.push('disconnect')};
 const chromium={connectOverCDP:async url=>{calls.push(['connect',url]);return browser},launch:async options=>{calls.push(['launch',options]);return browser}};
 return {calls,page,browser,chromium};
}
test('default attachment reuses profile and cleans up only its tab before disconnecting',async()=>{
 const m=browserMock();const s=await openSession(m.chromium,{},'America/Denver');
 assert.equal(s.attached,true);assert.equal(s.visible,true);assert.equal(s.page,m.page);
 assert.deepEqual(m.calls,[['connect','http://127.0.0.1:9222'],'newPage']);
 await s.close();assert.deepEqual(m.calls.slice(-2),['page.close','disconnect']);
});
test('custom CDP endpoint is honored and failed attachment never falls back to launch',async()=>{
 const m=browserMock();await openSession(m.chromium,{'cdp-url':'http://127.0.0.1:9333'},'UTC');
 assert.deepEqual(m.calls[0],['connect','http://127.0.0.1:9333']);
 m.chromium.connectOverCDP=async()=>{throw Error('ECONNREFUSED')};m.calls.length=0;
 await assert.rejects(openSession(m.chromium,{},'UTC'),/Start Chromium.*--launch-browser/);assert.deepEqual(m.calls,[]);
});
test('explicit launch retains previous browser settings and rejects mixed connection options',async()=>{
 const m=browserMock();const s=await openSession(m.chromium,{'launch-browser':true,headed:true,'executable-path':'/usr/bin/chromium'},'America/Denver');
 assert.equal(s.attached,false);assert.deepEqual(m.calls[0],['launch',{headless:false,executablePath:'/usr/bin/chromium'}]);
 assert.equal(m.calls[1][1].timezoneId,'America/Denver');await s.close();
 await assert.rejects(openSession(m.chromium,{'launch-browser':true,'cdp-url':'http://localhost:9222'},'UTC'),/either/);
 await assert.rejects(openSession(m.chromium,{proxy:'http://localhost:1234'},'UTC'),/require --launch-browser/);
});
test('setup failure and tab-close failure still disconnect the client',async()=>{
 const m=browserMock();m.browser.contexts=()=>[];
 await assert.rejects(openSession(m.chromium,{},'UTC'),/no existing browser context/);assert.equal(m.calls.at(-1),'disconnect');
 const n=browserMock();const s=await openSession(n.chromium,{},'UTC');n.page.close=async()=>{throw Error('already disconnected')};
 await assert.rejects(s.close(),/already disconnected/);assert.equal(n.calls.at(-1),'disconnect');
});

test('failed attached runs close their own tabs by default, including repeated failures',async()=>{
 const m=browserMock();
 for(let i=0;i<3;i++){
  const s=await openSession(m.chromium,{},'UTC');
  await s.close({failed:true});
 }
 assert.equal(m.calls.filter(c=>c==='newPage').length,3);
 assert.equal(m.calls.filter(c=>c==='page.close').length,3);
 assert.equal(m.calls.filter(c=>c==='disconnect').length,3);
});
test('keeping a failed tab requires explicit opt-in and never keeps successful or launched tabs',async()=>{
 for(const option of [true,'true']){
  const m=browserMock();const s=await openSession(m.chromium,{'keep-failed-tab':option},'UTC');
  await s.close({failed:true});assert.deepEqual(m.calls,[['connect','http://127.0.0.1:9222'],'newPage','disconnect']);
 }
 const disabled=browserMock();const d=await openSession(disabled.chromium,{'keep-failed-tab':'false'},'UTC');
 await d.close({failed:true});assert.deepEqual(disabled.calls.slice(-2),['page.close','disconnect']);
 const success=browserMock();const s=await openSession(success.chromium,{'keep-failed-tab':true},'UTC');
 await s.close();assert.deepEqual(success.calls.slice(-2),['page.close','disconnect']);
 const n=browserMock();const launched=await openSession(n.chromium,{'launch-browser':true,'keep-failed-tab':true},'UTC');
 await launched.close({failed:true});assert.deepEqual(n.calls.slice(-2),['page.close','disconnect']);
});
const {clearDiagnostics,requestFailure,failedResponse}=require('./run-diagnostics.cjs');
test('new run clears stale diagnostics while preserving checkpoints',async()=>{
 const fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path');
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'openmhz-diagnostics-'));
 try{
  for(const name of ['navigation-error-body.txt','navigation-error-headers.json','navigation-error.png','network-diagnostics.json','calls.json'])await fs.writeFile(path.join(dir,name),'prior run');
  await clearDiagnostics(dir);assert.deepEqual(await fs.readdir(dir),['calls.json']);await clearDiagnostics(dir);
 }finally{await fs.rm(dir,{recursive:true,force:true})}
});
test('network failures preserve exact URL and challenge response evidence',()=>{
 const url='https://api.openmhz.com/dcfems/calls?filter-code=6001';
 const detail=requestFailure({url:()=>url,method:()=>'GET',resourceType:()=>'fetch',failure:()=>({errorText:'net::ERR_FAILED'})});
 assert.equal(detail.url,url);assert.equal(detail.error,'net::ERR_FAILED');assert.equal(detail.method,'GET');
 const response=failedResponse({url:()=>url,status:()=>403,headers:()=>({'cf-mitigated':'challenge','content-type':'text/html','set-cookie':'private'})});
 assert.equal(response.status,403);assert.equal(response.headers['cf-mitigated'],'challenge');assert.equal(response.headers['set-cookie'],undefined);
});

const {collectionTimeouts}=require('./collect-openmhz.cjs');
test('discovery timeouts are opt-in and regular collector defaults stay unchanged',()=>{
 assert.deepEqual(collectionTimeouts(),{firstCallMs:null,paginationMs:45000});
 assert.deepEqual(collectionTimeouts({'first-call-timeout-ms':'10000','pagination-timeout-ms':'15000'}),{firstCallMs:10000,paginationMs:15000});
 assert.deepEqual(collectionTimeouts({'pagination-timeout-ms':'15000'}),{firstCallMs:null,paginationMs:15000});
 for(const key of ['first-call-timeout-ms','pagination-timeout-ms'])
  for(const value of ['0','-1','NaN','1.5','600001',true])assert.throws(()=>collectionTimeouts({[key]:value}),/milliseconds/);
});

const {collectionTarget,validCallTalkgroup}=require('./collect-openmhz.cjs');
const {collectionWindow,callsInWindow}=require('./collect-openmhz.cjs');
test('hour windows use Mountain time and open the page inside the selected slice',()=>{
 const date='2026-12-08';
 for(const [options,hours] of [[{},[0,24]],[{window:'first-half'},[0,12]],[{window:'second-half'},[12,24]],[{window:'second-half','start-hour':'18'},[18,24]],[{'start-hour':'8','end-hour':'11'},[8,11]]]){
  const w=collectionWindow(date,options);
  assert.deepEqual([w.startHour,w.endHour],hours);
  const start=Date.parse(w.startUtc),end=Date.parse(w.endUtc);
  const url=new URL(collectionTarget({'all-talkgroups':true},'dcfems',start,end).pageUrl);
  assert.equal(Number(url.searchParams.get('time')),(start+end)/2);
  assert.equal(url.searchParams.has('filter-type'),false);
 }
 assert.equal(collectionWindow(date,{window:'second-half'}).startUtc,'2026-12-08T19:00:00.000Z');
 const a=collectionWindow(date,{window:'first-half'}),b=collectionWindow(date,{window:'second-half'});
 assert.equal(a.endUtc,b.startUtc);
 const calls=[{_id:'a',time:'2026-12-08T18:59:59.000Z'},{_id:'b',time:a.endUtc},{_id:'c',time:b.endUtc}];
 assert.deepEqual(callsInWindow(calls,Date.parse(a.startUtc),Date.parse(a.endUtc)).map(c=>c._id),['a']);
 assert.deepEqual(callsInWindow(calls,Date.parse(b.startUtc),Date.parse(b.endUtc)).map(c=>c._id),['b']);
});
test('invalid hour windows fail before browser collection',()=>{
 for(const options of [{window:'bad'},{'start-hour':true},{'start-hour':'1.5'},{'start-hour':'-1'},{'start-hour':'24'},{'end-hour':'25'},{'start-hour':'12','end-hour':'12'},{window:'first-half','start-hour':'13'},{window:'second-half','start-hour':'8'}])
  assert.throws(()=>collectionWindow('2026-12-08',options));
});
test('hour windows preserve DST transitions and repeated-hour adjacency',()=>{
 const spring=collectionWindow('2026-03-08',{window:'first-half'});
 assert.equal(Date.parse(spring.endUtc)-Date.parse(spring.startUtc),11*3600000);
 assert.throws(()=>collectionWindow('2026-03-08',{'start-hour':'2'}),/does not exist/);
 const fall=collectionWindow('2026-11-01',{window:'first-half'});
 assert.equal(Date.parse(fall.endUtc)-Date.parse(fall.startUtc),13*3600000);
 const a=collectionWindow('2026-11-01',{'end-hour':'1'}),b=collectionWindow('2026-11-01',{'start-hour':'1'});
 assert.equal(a.endUtc,b.startUtc);
 assert.equal(b.startUtc,'2026-11-01T07:00:00.000Z');
});
test('unfiltered inventory keeps all valid groups without changing regular group filtering',()=>{
 const start=midnight('2026-12-09'),end=midnight('2026-12-10');
 const regular=collectionTarget({},'dcfems',start,end);
 assert.equal(regular.talkgroup,6001);
 assert.equal(new URL(regular.pageUrl).searchParams.get('filter-code'),'6001');
 assert.equal(validCallTalkgroup(5922,regular.talkgroup),false);
 const all=collectionTarget({'all-talkgroups':true},'dcfems',start,end);
 assert.equal(all.talkgroup,null);
 assert.equal(new URL(all.pageUrl).searchParams.has('filter-type'),false);
 assert.equal(new URL(all.pageUrl).searchParams.has('filter-code'),false);
 for(const n of [1,5922,63767,65535])assert.equal(validCallTalkgroup(n,all.talkgroup),true);
 for(const n of [0,-1,65536,1.2,'bad'])assert.equal(validCallTalkgroup(n,all.talkgroup),false);
 assert.throws(()=>collectionTarget({'all-talkgroups':true,talkgroup:'6001'},'dcfems',start,end),/not both/);
});
