// Temporary authenticated transfer helper. No source objects are modified.
const PREFIX = 'afpd-talkgroup-zips/5922/';
const SOURCE = /^afpd-talkgroup-zips\/5922\/(\d{1,2})\/(\d{1,2})\/(5922-(\d+)_([\w.-]+)-call_(\d+))\.json$/;
const dateFormat = new Intl.DateTimeFormat('en-CA', {timeZone:'America/Denver',year:'numeric',month:'2-digit',day:'2-digit'});
const timeFormat = new Intl.DateTimeFormat('sv-SE', {timeZone:'America/Denver',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
async function digest(bytes) {
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), b => b.toString(16).padStart(2,'0')).join('');
}
async function authorized(request, secret) {
  const value = request.headers.get('Authorization')?.replace(/^Bearer /,'') || '';
  const [a,b] = await Promise.all([digest(new TextEncoder().encode(value)),digest(new TextEncoder().encode(secret))]);
  let difference = 0;
  for (let i=0;i<a.length;i++) difference |= a.charCodeAt(i)^b.charCodeAt(i);
  return difference === 0;
}
export function duration(bytes) {
  const v = new DataView(bytes);
  const tag = p => String.fromCharCode(...new Uint8Array(bytes,p,4));
  function find(start,end,wanted) {
    for(let p=start;p+8<=end;) {
      let n=v.getUint32(p), header=8;
      if(n===1) {if(p+16>end)return null;n=Number(v.getBigUint64(p+8));header=16;}
      if(n===0)n=end-p;
      if(!Number.isSafeInteger(n)||n<header||p+n>end)return null;
      if(tag(p+4)===wanted)return [p+header,p+n];
      p+=n;
    }
    return null;
  }
  const moov=find(0,bytes.byteLength,'moov');
  if(!moov)return null;
  const mvhd=find(...moov,'mvhd');
  if(!mvhd)return null;
  const p=mvhd[0], version=v.getUint8(p), offset=version===1?20:12;
  if(![0,1].includes(version)||p+offset+(version===1?12:8)>mvhd[1])return null;
  const scale=v.getUint32(p+offset), ticks=version===1?Number(v.getBigUint64(p+offset+4)):v.getUint32(p+offset+4);
  return scale>0&&Number.isFinite(ticks)?ticks/scale:null;
}
export async function copyOne(env, key) {
  const match=SOURCE.exec(key);
  if(!match)throw new Error('Invalid source key');
  const epoch=Number(match[4]), date=dateFormat.format(new Date(epoch*1000));
  if(!Number.isSafeInteger(epoch)||date<'2026-06-30'||date>'2026-12-26')throw new Error('Unexpected source date');
  const utc=new Date(epoch*1000);
  if(utc.getUTCMonth()+1!==Number(match[1])||utc.getUTCDate()!==Number(match[2]))throw new Error('Source folder/time discrepancy');
  const source=await env.SOURCE.get(key);
  if(source&&source.size>131072)throw new Error('Oversized source metadata');
  const raw=source?await source.json():{};
  if(source&&(raw.talkgroup!==5922||!Number.isFinite(raw.call_length)||raw.call_length<0||!Number.isFinite(raw.start_time)||Math.abs(raw.start_time-epoch)>5))throw new Error('Invalid receiver metadata');
  const audioKey=key.replace(/\.json$/,'.m4a');
  const object=await env.SOURCE.get(audioKey);
  if(!object)return {status:'missing_source_audio',source_key:key};
  if(object.size<12||object.size>16777216)throw new Error('Unexpected audio size');
  const bytes=await object.arrayBuffer();
  if(String.fromCharCode(...new Uint8Array(bytes,4,4))!=='ftyp')throw new Error('Not an M4A');
  const audioDuration=duration(bytes);
  if(!source&&audioDuration===null)return {status:'missing_source_metadata',source_key:key};
  const sha256=await digest(bytes), size=bytes.byteLength;
  const filename=`dcfems-5922-${epoch}.m4a`, folder=`openmhz-afpd-law-2-${date}`, target=`openmhz/${folder}/${filename}`;
  let existing=await env.TARGET.get(target), status='existing';
  if(!existing) {
    const result=await env.TARGET.put(target,bytes,{onlyIf:new Headers({'If-None-Match':'*'}),httpMetadata:{contentType:'audio/mp4'},customMetadata:{sha256}});
    status=result?'copied':'existing';
    existing=await env.TARGET.get(target);
  }
  if(!existing||existing.size!==size)return {status:'conflict',source_key:key,target_key:target,reason:'Destination size differs; retained existing object'};
  if(await digest(await existing.arrayBuffer())!==sha256)return {status:'conflict',source_key:key,target_key:target,reason:'Destination hash differs; retained existing object'};
  const radioIds=[...new Set((raw.srcList||[]).map(x=>String(x.src)).filter(x=>/^[1-9]\d*$/.test(x)&&x!=='1'))];
  const sourceHash=await digest(new TextEncoder().encode(match[3]));
  const call={id:`trunk-recorder-5922-${epoch}-${sourceHash.slice(0,12)}`,epoch,timestamp_utc:utc.toISOString().replace('.000Z','Z'),timestamp_mountain:timeFormat.format(utc),displayed_seconds:source?raw.call_length:audioDuration,duration_source:source?'Trunk Recorder sidecar':'M4A movie header',talkgroup:5922,talkgroup_name:'Law 2 Northeast',original_filename:filename,radio_ids:radioIds,srcList:raw.srcList||[],freqList:raw.freqList||[],frequency_hz:raw.freq??(Number.isFinite(Number(match[5]))?Number(match[5]):null),emergency:raw.emergency,encrypted:raw.encrypted,source_metadata_bucket:'afpd-private-media',source_metadata_path:source?key:null,source_metadata_status:source?'available':'unavailable',source_audio_key:audioKey,receiver_original_filename:match[3]+'.m4a',receiver_start_time:raw.start_time??null,receiver_stop_time:raw.stop_time??null,source:'Trunk Recorder archive supplied by contributor',radio_metadata_status:radioIds.length?'available':'unavailable',sha256,size_bytes:size,audio_downloaded:true,audio_duration_seconds:audioDuration,source_duration_matches:source&&audioDuration!==null?Math.abs(audioDuration-raw.call_length)<=1:null,transcript:null,original_transcript:null,validated:false,audio_storage:{provider:'r2',bucket:'afpd-public-media',key:target,sha256,size_bytes:size,verified:true}};
  return {status,date,call};
}
export default {
  async fetch(request,env) {
    if(request.method!=='POST'||!await authorized(request,env.AUTH_TOKEN))return new Response('Forbidden',{status:403});
    try {
      if(Number(request.headers.get('Content-Length')||0)>50000)return new Response('Too large',{status:413});
      const args=await request.json(), route=new URL(request.url).pathname;
      if(route==='/list') {
        const prefix=args.prefix||PREFIX;
        if(prefix!==PREFIX&&!/^afpd-talkgroup-zips\/5922\/(7|8|9|10|11|12)\/(?:(?:[1-9]|[12]\d|3[01])\/)?$/.test(prefix))return new Response('Invalid prefix',{status:400});
        const result=await env.SOURCE.list({prefix,cursor:args.cursor||undefined,limit:1000});
        return Response.json({objects:result.objects.map(x=>({key:x.key,size:x.size,etag:x.etag,uploaded:x.uploaded})),truncated:result.truncated,cursor:result.cursor},{headers:{'Cache-Control':'no-store'}});
      }
      if(route==='/copy'&&Array.isArray(args.keys)&&args.keys.length<=40&&args.keys.every(k=>typeof k==='string'&&SOURCE.test(k))) {
        const rows=[];
        for(let i=0;i<args.keys.length;i+=12)rows.push(...await Promise.all(args.keys.slice(i,i+12).map(async key=>{try{return await copyOne(env,key);}catch(e){return {status:'error',source_key:key,error:String(e)};}})));
        return Response.json({rows},{headers:{'Cache-Control':'no-store'}});
      }
      return new Response('Invalid request',{status:400});
    }catch(e){return Response.json({error:String(e)},{status:500});}
  }
};
