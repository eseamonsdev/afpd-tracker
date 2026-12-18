#!/usr/bin/env node
/* Metadata-only collector: ordinary OpenMHz page pagination, no synthetic API calls. */
const { chromium } = require('playwright');
const { openSession } = require('./browser-session.cjs');
const { clearDiagnostics, requestFailure, failedResponse } = require('./run-diagnostics.cjs');
const fs = require('node:fs/promises');
const path = require('node:path');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const args = Object.fromEntries(process.argv.slice(2).map(x => {const [k,...v]=x.replace(/^--/,'').split('=');return [k,v.join('=') || true]}));
const zone = String(args.timezone || 'America/Denver');
function midnight(date) {
  let guess = Date.parse(date+'T00:00:00Z');
  const target=guess;
  const fmt=new Intl.DateTimeFormat('en-CA',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
  for(let i=0;i<4;i++){const p=Object.fromEntries(fmt.formatToParts(new Date(guess)).map(x=>[x.type,x.value]));const represented=Date.parse(`${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:${p.second}Z`);guess+=target-represented;}
  return guess;
}
function nextDate(d) {return new Date(Date.parse(d+'T00:00:00Z')+86400000).toISOString().slice(0,10)}
function validateDate(d) { if(!/^\d{4}-\d{2}-\d{2}$/.test(d)||!Number.isFinite(Date.parse(d+'T00:00:00Z'))||new Date(d+'T00:00:00Z').toISOString().slice(0,10)!==d) throw Error('Invalid calendar date: '+d);return d }
function collectionWindow(date, options={}) {
  validateDate(date);
  const presets={'full-day':[0,24],'first-half':[0,12],'second-half':[12,24]};
  const preset=options.window || 'full-day';
  if(!Object.hasOwn(presets,preset))throw Error('Invalid window: use full-day, first-half, or second-half');
  const [lower,upper]=presets[preset];
  function hour(key,fallback) {
    if(options[key]===undefined)return fallback;
    if(typeof options[key]==='boolean'||!/^\d{1,2}$/.test(String(options[key])))throw Error(`--${key} must be a whole hour`);
    return Number(options[key]);
  }
  const startHour=hour('start-hour',lower),endHour=hour('end-hour',upper);
  if(startHour<lower||endHour>upper||startHour>=endHour)throw Error('Hours must be increasing and within the selected window');
  const dayStart=midnight(date),dayEnd=midnight(nextDate(date));
  const fmt=new Intl.DateTimeFormat('en-CA',{timeZone:zone,hour:'2-digit',hourCycle:'h23'});
  function boundary(hour) {
    if(hour===24)return dayEnd;
    // Use wall-clock hours, including 23/25-hour DST days. On the fall-back
    // day choose the first occurrence of a repeated hour, keeping slices adjacent.
    for(let t=dayStart;t<dayEnd;t+=3600000)if(Number(fmt.format(new Date(t)))===hour)return t;
    throw Error(`Hour ${hour} does not exist on ${date} in ${zone}`);
  }
  const start=boundary(startHour),end=boundary(endHour);
  return {startHour,endHour,startUtc:new Date(start).toISOString(),endUtc:new Date(end).toISOString(),fullDay:startHour===0&&endHour===24};
}
function collectionTimeouts(options={}) {
  function milliseconds(key, fallback) {
    if(options[key] === undefined)return fallback;
    const value=Number(options[key]);
    if(typeof options[key] === 'boolean'||!Number.isInteger(value)||value<1||value>600000)
      throw Error(`--${key} must be an integer from 1 to 600000 milliseconds`);
    return value;
  }
  return {firstCallMs:milliseconds('first-call-timeout-ms',null),paginationMs:milliseconds('pagination-timeout-ms',45000)};
}

function collectionTarget(options,system,start,end) {
  const all=options['all-talkgroups']===true||options['all-talkgroups']==='true';
  if(all&&options.talkgroup!==undefined)throw Error('Choose --talkgroup or --all-talkgroups, not both');
  const talkgroup=all?null:Number(options.talkgroup||6001);
  if(!all&&(!Number.isInteger(talkgroup)||talkgroup<1||talkgroup>65535))throw Error('Invalid talkgroup');
  const query=new URLSearchParams({time:String(Math.floor((start+end)/2))});
  if(!all){query.set('filter-type','talkgroup');query.set('filter-code',String(talkgroup));}
  return {talkgroup,pageUrl:'https://openmhz.com/system/'+encodeURIComponent(system)+'?'+query};
}
function validCallTalkgroup(value,target) {
  return Number.isInteger(Number(value))&&Number(value)>=1&&Number(value)<=65535&&(target===null||Number(value)===target);
}
function callsInWindow(calls, start, end) {
  return [...calls].filter(c=>Date.parse(c.time)>=start&&Date.parse(c.time)<end).sort((a,b)=>Date.parse(a.time)-Date.parse(b.time)||a._id.localeCompare(b._id));
}

async function collect(date) {
  validateDate(date);
  const timeouts=collectionTimeouts(args);
  const window=collectionWindow(date,args);
  const start=Date.parse(window.startUtc),end=Date.parse(window.endUtc);
  if(end>Date.now())throw Error('Only finished collection windows may be audited');
  const system=String(args.system||'dcfems'),gap=Number(args['buffer-ms']||500);
  const target=collectionTarget(args,system,start,end),tg=target.talkgroup;
  if(!Number.isFinite(start)||!Number.isFinite(gap)||gap<0)throw Error('Invalid arguments');
  const out=path.resolve(String(args.output||'openmhz-results'),date,...(window.fullDay?[]:[`hours-${String(window.startHour).padStart(2,'0')}-${String(window.endHour).padStart(2,'0')}`]));await fs.mkdir(out,{recursive:true});
  await clearDiagnostics(out);
  const pageUrl=target.pageUrl;
  const calls=new Map(),batches=[],networkDiagnostics=[],pending=new Set();let failure=null,session,page,requests=0,queue=Promise.resolve(),closing=false;
  const begun=new Date().toISOString();
  const progressMs=Number(args['progress-seconds']||10)*1000;
  if(!Number.isFinite(progressMs)||progressMs<1000)throw Error('--progress-seconds must be at least 1');
  let phase='starting browser', lastDataAt=Date.now(), lastGrowthAt=Date.now(), progressTimer, progressTask=null;
  const clock=new Intl.DateTimeFormat('en-US',{timeZone:zone,month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false,timeZoneName:'short'});
  const fmt=t=>Number.isFinite(t)?clock.format(new Date(t)):'not yet available';
  const log=message=>console.log(`[${date} TG ${tg} +${Math.floor((Date.now()-Date.parse(begun))/1000)}s] ${message}`);
  async function progress(){
    let visible='waiting for rows';
    if(page&&!page.isClosed()){
      try {
        const ids=await page.locator('#calls tbody tr[data-callid]').evaluateAll(rows=>rows.filter(row=>{const r=row.getBoundingClientRect();return r.bottom>0&&r.top<window.innerHeight}).map(row=>row.dataset.callid),undefined,{timeout:1500});
        if(ids.length){const top=calls.get(ids[0]),bottom=calls.get(ids.at(-1));visible=`visible top ${fmt(Date.parse(top?.time))}; bottom ${fmt(Date.parse(bottom?.time))}`;}
      }catch{visible='visible rows unavailable';}
    }
    const b=bounds(),idle=Math.floor((Date.now()-lastDataAt)/1000),noGrowth=Math.floor((Date.now()-lastGrowthAt)/1000);
    log(`${phase} | ${visible} | ${selected().length} calls; ${requests} requests | ${batches.length?`last response ${idle}s ago`:'no response yet'}${noGrowth>=20?`; no new calls for ${noGrowth}s (waiting)`:''} | captured ${fmt(b.oldest)} → ${fmt(b.newest)}`);
  }
  log(`START | ${zone} | hours ${window.startHour}:00–${window.endHour}:00 | buffer ${gap}ms | progress every ${progressMs/1000}s`);
  progressTimer=setInterval(()=>{if(!progressTask&&!closing){progressTask=progress().catch(()=>{}).finally(()=>{progressTask=null})}},progressMs);

  const isList=u=>{const x=new URL(u);return (x.hostname==='openmhz.com'||x.hostname.endsWith('.openmhz.com'))&&x.pathname.startsWith(`/${system}/calls`)};
  const fail=e=>{failure ||= String(e)};
  const check=()=>{if(failure)throw Error(failure)};
  const bounds=()=>{let oldest=Infinity,newest=-Infinity;for(const c of calls.values()){const t=Date.parse(c.time);oldest=Math.min(oldest,t);newest=Math.max(newest,t);}return {oldest,newest}};
  const selected=()=>callsInWindow(calls.values(),start,end);
  async function checkpoint(){const dest=path.join(out,'calls.json');await fs.writeFile(dest,JSON.stringify({date,timezone:zone,system,talkgroup:tg,collectionWindow:window,calls:selected()},null,2)+'\n')}
  async function waitFor(pred,timeoutMs=45000,message='Pagination stalled; completeness has NOT been established'){const deadline=Date.now()+timeoutMs;while(!pred()){check();if(Date.now()>deadline)throw Error(message);await sleep(100)}check()}
  try {
    phase=args['launch-browser']?'launching browser':'attaching to Chromium';
    session=await openSession(chromium,args,zone);page=session.page;
    log(session.attached?'Attached to existing Chromium; collecting in a new tab':'Launched collector browser');
    // Scope interception to our tab, leaving the user's other tabs untouched.
    await page.route('**/*',async route=>{
      const req=route.request();if(req.resourceType()==='media'||/\.(m4a|mp3|wav|aac|ogg)(?:[?#]|$)/i.test(req.url()))return route.abort();
      if(!isList(req.url()))return route.continue();
      const task=queue.then(async()=>{
        if(closing||failure)return route.abort();
        if(++requests>Number(args['max-requests']||500)){fail('Request cap reached');return route.abort()}
        await route.continue();
        const response=await req.response();if(response)await response.finished();
        // Buffer begins AFTER the preceding response finishes, not at request start.
        await sleep(gap);
      });queue=task.catch(e=>fail(e.message));await queue;
    });
    page.on('console',message=>{if(['error','warning'].includes(message.type())&&networkDiagnostics.length<100)networkDiagnostics.push({kind:'console',at:new Date().toISOString(),type:message.type(),text:message.text()})});
    page.on('pageerror',error=>{if(networkDiagnostics.length<100)networkDiagnostics.push({kind:'pageerror',at:new Date().toISOString(),error:error.message})});
    page.on('response',response=>{
      if(!isList(response.url())||closing)return;
      const task=(async()=>{
        if(!response.ok()){networkDiagnostics.push(failedResponse(response));throw Error(`HTTP ${response.status()} on call list ${response.url()}; stopped. Retry-After: ${response.headers()['retry-after']||'none'}`);}
        const data=await response.json();if(!Array.isArray(data.calls))throw Error('Unexpected call-list response');
        const beforeCount=calls.size;
        for(const c of data.calls){if(!validCallTalkgroup(c.talkgroupNum,tg)||!c._id||!Number.isFinite(Date.parse(c.time)))throw Error('Unexpected call metadata');calls.set(c._id,c)}
        batches.push({url:response.url(),status:response.status(),receivedAt:new Date().toISOString(),calls:data.calls});
        lastDataAt=Date.now();if(calls.size>beforeCount)lastGrowthAt=lastDataAt;
      })().catch(e=>fail(e.message));pending.add(task);task.finally(()=>pending.delete(task));
    });
    page.on('requestfailed',req=>{if(!closing&&isList(req.url())){const detail=requestFailure(req);networkDiagnostics.push(detail);fail(`Call-list request failed: ${detail.error} (${detail.method} ${detail.url})`)}});
    phase='loading page';
    const nav=await page.goto(pageUrl,{waitUntil:'domcontentloaded',timeout:60000});
    if(nav&&!nav.ok()&&session.visible&&(await nav.allHeaders())['cf-mitigated']==='challenge'){
      phase='waiting for manual browser verification';
      log('Cloudflare verification: complete it in the visible browser. Waiting up to 5 minutes; no automatic challenge solving.');
      try {
        await page.locator('#calls tbody tr[data-callid]').first().waitFor({state:'visible',timeout:300000});
        log('OpenMHz call rows loaded after manual verification');
      }catch{
        // Keep the original HTTP diagnostics when verification does not finish.
      }
    }
    if(nav&&!nav.ok()&&!(session.visible&&await page.locator('#calls tbody tr[data-callid]').count())){
      console.error('HTTP:',nav.status(),nav.statusText());
      // Diagnostic failures must not hide the original navigation error.
      try {
        const headers=await nav.allHeaders();
        console.error('Headers:',JSON.stringify(headers,null,2));
        await fs.writeFile(path.join(out,'navigation-error-headers.json'),JSON.stringify(headers,null,2)+'\n');
      }catch(e){console.error('Could not capture response headers:',e.message)}
      try {
        const body=await nav.text();
        console.error('Body:',body.slice(0,8000));
        await fs.writeFile(path.join(out,'navigation-error-body.txt'),body);
      }catch(e){console.error('Could not capture response body:',e.message)}
      try {
        await page.screenshot({path:path.join(out,'navigation-error.png'),fullPage:true,timeout:10000});
      }catch(e){console.error('Could not capture navigation screenshot:',e.message)}
      throw Error(`Navigation HTTP ${nav.status()}`);
    }
    // Discovery uses one shared deadline for the initial response and first row.
    // Without an override, retain the regular 45s response + 15s row defaults.
    const firstDeadline=timeouts.firstCallMs===null?null:Date.now()+timeouts.firstCallMs;
    await waitFor(()=>batches.length>0,timeouts.firstCallMs??45000,'Timed out waiting for call-list data; completeness has NOT been established');
    await page.locator('#calls tbody tr[data-callid]').first().waitFor({timeout:firstDeadline===null?15000:Math.max(1,firstDeadline-Date.now())});
    const autoplay=page.locator('.button-item.active').filter({hasText:'Autoplay'});if(await autoplay.count())await autoplay.click();
    for(const direction of ['older','newer']){
      phase=`scrolling ${direction}`;log(phase);
      const reached=()=>direction==='older'?bounds().oldest<start:bounds().newest>=end;
      for(let i=0;!reached()&&i<Number(args['max-scrolls']||500);i++){
        check();await queue;await checkpoint();
        const before=calls.size;
        await page.evaluate(()=>window.scrollTo(0,document.documentElement.scrollHeight/2));await sleep(100);
        await page.evaluate(d=>window.scrollTo(0,d==='older'?document.documentElement.scrollHeight:0),direction);
        await waitFor(()=>calls.size>before,timeouts.paginationMs);
      }
      if(!reached())throw Error(`Did not cross ${direction} requested window boundary`);
      log(`${direction} requested window boundary reached`);
    }
    await Promise.all([...pending]);check();
  }catch(e){fail(e.message)}finally{
    closing=true;clearInterval(progressTimer);if(progressTask)await progressTask;phase='saving results';if(session){if(failure&&session.attached&&(args['keep-failed-tab']===true||args['keep-failed-tab']==='true'))log('Keeping the failed collection tab open as requested by --keep-failed-tab.');try{await session.close({failed:!!failure})}catch(e){fail(`Browser cleanup failed: ${e.message}`)}}await Promise.allSettled([...pending]);await checkpoint();
    await fs.writeFile(path.join(out,'network-diagnostics.json'),JSON.stringify({date,talkgroup:tg,startedAt:begun,events:networkDiagnostics},null,2)+'\n');
    await fs.writeFile(path.join(out,'browser-batches.json'),JSON.stringify(batches,null,2)+'\n');
    const b=bounds();const summary={date,timezone:zone,system,talkgroup:tg,collectionWindow:window,pageUrl,startedAt:begun,finishedAt:new Date().toISOString(),status:failure?'incomplete':'complete',error:failure,count:selected().length,listRequests:requests,bufferAfterResponseMs:gap,firstCallTimeoutMs:timeouts.firstCallMs,paginationTimeoutMs:timeouts.paginationMs,olderBoundaryReached:b.oldest<start,newerBoundaryReached:b.newest>=end,audioDownloaded:false};
    await fs.writeFile(path.join(out,'summary.json'),JSON.stringify(summary,null,2)+'\n');log(`${failure?'INCOMPLETE':'COMPLETE'} | ${summary.count} unique calls | ${requests} requests | both requested window boundaries ${summary.olderBoundaryReached&&summary.newerBoundaryReached?'reached':'not reached'} | results: ${out}`);
  }
  if(failure)throw Error(failure);
}
module.exports={midnight,nextDate,validateDate,collectionWindow,callsInWindow,collectionTimeouts,collectionTarget,validCallTalkgroup};
if(require.main===module)(async()=>{const start=String(args.date||args.from||'2026-10-29'),end=String(args.to||start);validateDate(start);validateDate(end);if(!/^\d{4}-\d{2}-\d{2}$/.test(start)||!/^\d{4}-\d{2}-\d{2}$/.test(end)||start>end)throw Error('Use --date=YYYY-MM-DD or --from=... --to=...');for(let d=start;d<=end;d=nextDate(d))await collect(d)})().catch(e=>{console.error(`ERROR: ${e.message.split('\n')[0]}`);process.exitCode=1});
