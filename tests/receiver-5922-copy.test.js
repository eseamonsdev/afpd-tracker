import test from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import worker,{copyOne,duration} from '../scripts/receiver_5922_copy_worker.js';
globalThis.crypto ??= webcrypto;
const key='afpd-talkgroup-zips/5922/7/1/5922-1782864153_772393750.0-call_970781.json';
const raw={talkgroup:5922,start_time:1782864154,call_length:2,freq:772393750,srcList:[{src:14590044,pos:0},{src:1},{src:14590044,pos:1}]};
function box(tag,data) {const b=new Uint8Array(8+data.length);new DataView(b.buffer).setUint32(0,b.length);b.set(new TextEncoder().encode(tag),4);b.set(data,8);return b;}
const head=new Uint8Array(24);new DataView(head.buffer).setUint32(12,1000);new DataView(head.buffer).setUint32(16,1920);
const ftyp=box('ftyp',new Uint8Array(8)),moov=box('moov',box('mvhd',head));
const audio=new Uint8Array(ftyp.length+moov.length);audio.set(ftyp);audio.set(moov,ftyp.length);
function bucket(objects={}) {return {objects,writes:0,async get(k){const b=this.objects[k];return b?{size:b.byteLength,async arrayBuffer(){return b.slice().buffer;},async json(){return JSON.parse(new TextDecoder().decode(b));}}:null;},async put(k,b,options){assert.equal(options.onlyIf.get('If-None-Match'),'*');if(this.objects[k])return null;this.writes++;this.objects[k]=new Uint8Array(b);return {key:k};}};}
function env(){return {SOURCE:bucket({[key]:new TextEncoder().encode(JSON.stringify(raw)),[key.replace('.json','.m4a')]:audio}),TARGET:bucket(),AUTH_TOKEN:'unit-test'};}
test('copy uses Mountain day, source filename epoch, verified bytes and unique radio IDs',async()=>{const e=env(),r=await copyOne(e,key);assert.equal(r.status,'copied');assert.equal(r.date,'2026-06-30');assert.equal(r.call.epoch,1782864153);assert.equal(r.call.receiver_start_time,1782864154);assert.equal(r.call.audio_duration_seconds,1.92);assert.deepEqual(r.call.radio_ids,['14590044']);assert.equal(r.call.audio_storage.verified,true);assert.match(r.call.id,/^[\w.-]{1,150}$/);assert.equal(e.TARGET.writes,1);assert.equal((await copyOne(e,key)).status,'existing');assert.equal(e.TARGET.writes,1);});
test('different existing bytes are retained and reported',async()=>{const e=env(),first=await copyOne(e,key);e.TARGET.objects[first.call.audio_storage.key][0]^=1;const original=e.TARGET.objects[first.call.audio_storage.key].slice();const r=await copyOne(e,key);assert.equal(r.status,'conflict');assert.deepEqual(e.TARGET.objects[first.call.audio_storage.key],original);assert.equal(e.TARGET.writes,1);});
test('missing source audio stays absent',async()=>{const e=env();delete e.SOURCE.objects[key.replace('.json','.m4a')];assert.equal((await copyOne(e,key)).status,'missing_source_audio');assert.equal(e.TARGET.writes,0);});
test('audio without a sidecar remains playable without inventing radio IDs',async()=>{const e=env();delete e.SOURCE.objects[key];const r=await copyOne(e,key);assert.equal(r.status,'copied');assert.deepEqual(r.call.radio_ids,[]);assert.equal(r.call.source_metadata_path,null);assert.equal(r.call.source_metadata_status,'unavailable');assert.equal(r.call.receiver_start_time,null);assert.equal(r.call.displayed_seconds,1.92);assert.equal(r.call.frequency_hz,772393750);assert.equal(r.call.duration_source,'M4A movie header');});
test('other talkgroups and inconsistent source dates are rejected',async()=>{await assert.rejects(copyOne(env(),key.replace('/7/1/','/8/1/')),/folder/);await assert.rejects(copyOne(env(),key.replace('/5922/','/6001/')),/Invalid source/);});
test('authentication blocks reads and writes without the temporary token',async()=>{const e=env();const r=await worker.fetch(new Request('https://example.com/list',{method:'POST',body:'{}'}),e);assert.equal(r.status,403);assert.equal(e.TARGET.writes,0);});
test('duration parser handles valid M4A and rejects missing movie metadata',()=>{assert.equal(duration(audio.buffer),1.92);assert.equal(duration(ftyp.buffer),null);});
