import { rowTemplate } from "./radio-row-fixture.js";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../public/js/radio-player-core.js", import.meta.url), "utf8") + "\n" + readFileSync(new URL("../public/js/police-radio.js", import.meta.url), "utf8");

class Element {
  constructor(tag = "div") {
    this.tag = tag;
    this.attrs = new Map();
    this.style = {};
    this.readyState = 4;
    this.listeners = new Map();
    this.children = [];
    this.options = [];
    this.value = "";
    this.textContent = "";
    this.paused = true;
    this.ended = false;
    this.duration = NaN;
    this.currentTime = 0;
    this.error = null;
    this.loads = 0;
  }
  set src(value) { this.attrs.set("src", value); }
  set textContent(value) { this._text = value; this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  get src() { return this.getAttribute("src"); }
  setAttribute(key, value) { this.attrs.set(key, String(value)); }
  getAttribute(key) { return this.attrs.get(key) ?? null; }
  hasAttribute(key) { return this.attrs.has(key); }
  removeAttribute(key) { this.attrs.delete(key); }
  addEventListener(name, handler) {
    const listeners = this.listeners.get(name) ?? [];
    listeners.push(handler);
    this.listeners.set(name, listeners);
  }
  emit(name, event = {}) { for (const handler of this.listeners.get(name) ?? []) handler(event); }
  contains(element) { return this === element || this.children.some(child => child.contains(element)); }
  focus() { this.emit("focus"); }
  click() { this.emit("click"); }
  pause() { if (!this.paused) { this.paused = true; this.emit("pause"); } }
  play() {
    this.paused = false;
    this.ended = false;
    this.emit("play");
    this.emit("playing");
    return Promise.resolve();
  }
  load() { this.loads++; this.duration = NaN; this.currentTime = 0; this.error = null; this.ended = false; }
  after(...elements) { this.sibling = elements[0]; this.afterElements = elements; }
  append(...children) {
    for (const child of children) this.children.push(...(child.tag === "fragment" ? child.children : [child]));
  }
  replaceChildren(...children) { this._text = ""; this.children = children; this.options = []; this.value = ""; }
  add(option) { this.options.push(option); if (this.options.length === 1) this.value = option.value; }
}

async function playerFixture(fixtureCalls, hostname, fixtureDate = "2026-09-11", search = "", transcriptEnabled = true, associations = null, unified = false) {
  const elements = new Map(["archive", "month", "day", "audio", "play", "seek", "autoplay",
    "clips", "clips-section", "status", "current", "current-radio-ids", "player-message", "player-panel", "elapsed", "duration",
    "transcript-toggle", "transcript-download", "transcript", "transcript-status", "transcript-text", "transcript-availability", "verification-count", "transcription-count", "review-progress", "progress-date"]
    .map(name => [`radio-${name}`, new Element(name === "audio" ? "audio" : "div")]));
  elements.get("radio-autoplay").setAttribute("aria-pressed", "false");
  if (unified) {
    for (const name of ["talkgroup", "talkgroup-description", "talkgroup-note", "coverage", "calendar", "heading", "full-day"]) elements.set(`radio-${name}`, new Element());
    elements.delete("radio-month"); elements.delete("radio-day");
    elements.get("radio-coverage").hidden = true;
  }
  const players = [elements.get("radio-audio")];
  const dates = [fixtureDate, "2026-09-10"];
  const fetchedAudio = [], revokedUrls = [], objectSources = new Map(), objectBlobs = new Map(), failedAudio = new Set();
  let objectNumber = 0;
  const window = { location: new URL(`https://${hostname ?? "localhost"}/police-radio/${search}`) };
  if (unified) window.RadioDatePicker = { create(container, options) { container.picker = options; return {value:options.value}; } };
  const metadataRequests = [];
  const replacements = [];
  window.history = {
    state: { preserved: true },
    replaceState(state, _, href) {
      replacements.push(href);
      window.location = new URL(href);
      this.state = state;
    }
  };
  const document = {
    querySelectorAll: () => [elements.get("radio-calendar"), elements.get("radio-talkgroup")].filter(Boolean),
    getElementById: id => id === "radio-clip-row-template" ? rowTemplate(Element) : elements.get(id),
    createElementNS: (_, tag) => new Element(tag),
    createDocumentFragment: () => new Element("fragment"),
    createElement(tag) {
      const element = new Element(tag);
      if (tag === "audio") players.push(element);
      return element;
    }
  };
  vm.runInNewContext(source, {
    document, window, Intl, Date, AbortController, Blob,
    URL: class extends URL {
      static createObjectURL(blob) {
        const url = `blob:test-${++objectNumber}`;
        objectSources.set(url, blob.source);
        objectBlobs.set(url, blob);
        return url;
      }
      static revokeObjectURL(url) { revokedUrls.push(url); }
    },
    Option: class { constructor(text, value) { this.text = text; this.value = value; } },
    fetch: async (url) => {
      if (url.endsWith("officer-associations.json")) {
        if (associations instanceof Error) throw associations;
        return { ok: true, json: async () => associations };
      }
      if (url.endsWith(".m4a")) {
        fetchedAudio.push(url);
        if (failedAudio.has(url)) return { ok: false };
        return { ok: true, blob: async () => ({ source: url }) };
      }
      metadataRequests.push(url);
      if (unified && url.endsWith("index.json")) {
        const law2 = url.endsWith("law-2-index.json");
        const values = law2 ? [fixtureDate, "2026-09-08", "2026-12-01"] : dates;
        return {ok:true,json:async()=>({afpdRadioIds:["14590090"], days:values.map(date=>({
          date, folder:`openmhz-afpd-${law2?"law-2":url.endsWith("6036-index.json")?"6036":"car-to-car"}-${date}`, count:fixtureCalls?.length??4,
          enableDay:date!=="2026-12-01", enableTranscription:true, coverageNote:law2?"Partial day":""
        }))})};
      }
      return { ok: true, json: async () => url.endsWith("index.json")
        ? { days: dates.map(date => ({ date, folder: date, count: fixtureCalls?.length ?? 4 })) }
        : { date: unified ? url.match(/\d{4}-\d{2}-\d{2}/)?.[0] : dates.find(date => url.includes(date)), enableTranscription: typeof transcriptEnabled === "function" ? transcriptEnabled(dates.find(date => url.includes(date))) : transcriptEnabled, calls: fixtureCalls ?? Array.from({ length: 4 }, (_, i) => ({
          epoch: 1789100000 + i * 10, displayed_seconds: 5, original_filename: `call-${i}.m4a`
        })) } };
    }
  });
  await new Promise(resolve => setImmediate(resolve));
  const get = name => elements.get(`radio-${name}`);
  const select = i => get("clips").children[i].children[0].click();
  const active = () => players.find(player => !player.paused);
  const finish = player => { player.ended = true; player.paused = true; player.emit("ended"); };
  return { get, select, players, active, finish, fetchedAudio, revokedUrls, failedAudio, window, replacements, metadataRequests, objectBlobs,
    settle: () => new Promise(resolve => setImmediate(resolve)),
    sourceFor: player => objectSources.get(player.src) ?? player.src };
}

test("unified talkgroup selector preserves missing dates, hides audio, and restores playback controls after choosing an available date", async () => {
  const calls=[{epoch:1789100000,displayed_seconds:5,original_filename:"test.m4a",radio_ids:["14590090"],transcript:"Test"}];
  const f=await playerFixture(calls,"localhost","2026-09-11","?talkgroup=5922&date=2026-09-08&keep=1#clips",true,null,true);
  assert.equal(f.get("talkgroup").value,"5922");
  assert.equal(f.get("calendar").picker.value,"2026-09-08");
  assert.equal(f.get("calendar").picker.days.some(day=>day.date==="2026-12-01"),false);
  assert.match(f.get("talkgroup-description").textContent,/Law 2 Northeast/);
  assert.equal(f.get("coverage").textContent,"Partial day");
  assert.match(f.get("transcript-download").getAttribute("href"),/law-2-transcript-2026-09-08/);
  f.select(0); await f.settle();
  f.get("talkgroup").value="6001"; f.get("talkgroup").emit("change"); await f.settle();
  assert.equal(f.get("calendar").picker.value,"2026-09-08");
  assert.match(f.get("status").textContent,/No AFPD Car to Car recordings are available for September 8, 2026/);
  assert.equal(f.get("player-panel").hidden,true);
  assert.equal(f.get("clips-section").hidden,true);
  assert.equal(f.get("clips").children.length,0);
  assert.equal(f.window.location.searchParams.get("date"),"2026-09-08");
  assert.match(f.get("talkgroup-description").textContent,/car-to-car/);
  assert.equal(f.get("talkgroup-note").hidden,true);
  assert.equal(f.get("coverage").hidden,true);
  assert.equal(f.get("current").textContent,"Choose a clip to listen");
  assert.equal(f.active(),undefined);
  assert.equal(f.window.location.searchParams.get("talkgroup"),"6001");
  assert.equal(f.window.location.searchParams.get("keep"),"1");
  assert.equal(f.window.location.hash,"#clips");
  f.get("calendar").picker.onChange("2026-09-11");await f.settle();
  assert.equal(f.get("player-panel").hidden,false);
  assert.equal(f.get("clips-section").hidden,false);
  f.get("talkgroup").value="5922"; f.get("talkgroup").emit("change"); await f.settle();
  assert.equal(f.get("calendar").picker.value,"2026-09-11","shared date survives a talkgroup change");
  assert.match(f.get("transcript-download").getAttribute("href"),/law-2-transcript-2026-09-11/);
});

test("unavailable dates in shared URLs stay selected and do not fetch any other day's recordings", async () => {
  const f=await playerFixture(undefined,"localhost","2026-09-11","?talkgroup=5922&date=2030-01-01",true,null,true);
  assert.equal(f.get("calendar").picker.value,"2030-01-01");
  assert.equal(f.get("calendar").picker.allowUnavailable,true);
  assert.equal(f.window.location.searchParams.get("date"),"2030-01-01");
  assert.match(f.get("status").textContent,/No Law 2 Northeast recordings are available for January 1, 2030/);
  assert.equal(f.get("player-panel").hidden,true);
  assert.equal(f.metadataRequests.some(url=>url.endsWith("calls.json")),false);
  f.get("talkgroup").value="6001";f.get("talkgroup").emit("change");await f.settle();
  assert.equal(f.get("calendar").picker.value,"2030-01-01");
  const invalid=await playerFixture(undefined,"localhost","2026-09-11","?talkgroup=5922&date=2026-02-30",true,null,true);
  assert.equal(invalid.get("calendar").picker.value,"2026-09-11");
});

test("days with no playable audio keep the player and clip section hidden", async () => {
  for(const calls of [[],[{epoch:1789100000,displayed_seconds:0,original_filename:"missing.m4a",audio_status:"unavailable",playback_url:"/records/openmhz/place-holder-audio.m4a"}]]) {
    const f=await playerFixture(calls,"localhost","2026-09-11","",true,null,true);
    assert.equal(f.get("player-panel").hidden,true);
    assert.equal(f.get("clips-section").hidden,true);
    assert.equal(f.get("transcript-download").hidden,true);
  }
});

test("rapid talkgroup changes leave only the last requested talkgroup and its calendar", async () => {
  const f=await playerFixture(undefined,"localhost","2026-09-11","?talkgroup=invalid",true,null,true);
  assert.equal(f.get("talkgroup").value,"6001");
  f.get("talkgroup").value="5922";f.get("talkgroup").emit("change");
  f.get("talkgroup").value="6001";f.get("talkgroup").emit("change");
  await f.settle();
  assert.equal(f.window.location.searchParams.get("talkgroup"),"6001");
  assert.ok(f.get("calendar").picker.days.every(day=>day.folder.includes("car-to-car")));
  assert.match(f.get("talkgroup-description").textContent,/car-to-car/);
  assert.equal(f.get("clips-section").getAttribute("aria-busy"),"false");
});

test("transcript panel follows manual selection, autoplay, day resets and visibility", async () => {
  const calls = [
    { epoch: 1789100000, displayed_seconds: 5, original_filename: "verified.m4a", transcript: "Reviewed [unclear] wording.", validated: true },
    { epoch: 1789100010, displayed_seconds: 5, original_filename: "draft.m4a", transcript: "<b>Unverified draft</b>", validated: false }
  ];
  const f = await playerFixture(calls);
  const toggle = f.get("transcript-toggle"), panel = f.get("transcript");
  assert.equal(panel.hidden, true);
  assert.equal(toggle.disabled, false);
  toggle.click();
  assert.equal(toggle.getAttribute("aria-pressed"), "true");
  assert.equal(f.get("transcript-text").textContent, "Choose a clip to see its transcript.");
  f.select(0);
  assert.equal(f.get("transcript-text").textContent, calls[0].transcript);
  assert.equal(f.get("transcript-status").textContent, "✓ Verified");
  assert.equal(f.get("transcript-status").getAttribute("data-verified"), "true");
  f.get("autoplay").click();
  f.finish(f.active());
  assert.equal(f.get("transcript-text").textContent, calls[1].transcript);
  assert.equal(f.get("transcript-text").children.length, 0, "transcripts remain plain text");
  assert.equal(f.get("transcript-status").textContent, "AI-generated · Unverified");
  assert.equal(f.get("transcript-status").getAttribute("data-verified"), "false");
  f.get("day").value = "2026-09-10";
  f.get("day").emit("change");
  await f.settle();
  assert.equal(f.get("transcript-text").textContent, "Choose a clip to see its transcript.");
  assert.equal(f.get("transcript-status").hidden, true);
  toggle.click();
  assert.equal(panel.hidden, true);
  assert.equal(f.get("transcript-text").textContent, "");
});

test("missing, blank and malformed transcripts use the fallback without a review badge", async () => {
  const values = [undefined, "", "  ", null, 17];
  const f = await playerFixture(values.map((transcript, index) => ({
    epoch: 1789100000 + index * 10, displayed_seconds: 5,
    original_filename: `missing-${index}.m4a`, transcript, validated: true
  })));
  f.get("transcript-toggle").click();
  values.forEach((_, index) => {
    f.select(index);
    assert.equal(f.get("transcript-text").textContent, "[no transcript available]");
    assert.equal(f.get("transcript-status").hidden, true);
    assert.ok(f.active(), "missing text must not block audio playback");
  });
});

test("days without enabled transcripts hide the button and panel while audio still plays", async () => {
  for (const flag of [false, null, "true"]) {
    const f = await playerFixture([
      { epoch: 1789100000, displayed_seconds: 5, original_filename: "hidden.m4a", transcript: "Existing text" }
    ], undefined, "2026-09-11", "", flag);
    assert.equal(f.get("transcript-toggle").hidden, true);
    assert.equal(f.get("transcript-toggle").disabled, true);
    assert.equal(f.get("transcript").hidden, true);
    assert.equal(f.get("transcript-availability").hidden, false);
    f.get("transcript-toggle").click();
    f.select(0);
    assert.equal(f.get("transcript").hidden, true);
    assert.equal(f.get("transcript-text").textContent, "");
    assert.ok(f.active());
  }
});

test("switching days respects transcript availability and clears the previous clip text", async () => {
  const f = await playerFixture([
    { epoch: 1789100000, displayed_seconds: 5, original_filename: "draft.m4a", transcript: "First day's draft" }
  ], undefined, "2026-09-11", "", date => date === "2026-09-11");
  f.get("transcript-toggle").click();
  f.select(0);
  assert.equal(f.get("transcript-text").textContent, "First day's draft");
  f.get("day").value = "2026-09-10";
  f.get("day").emit("change");
  await f.settle();
  assert.equal(f.get("transcript-toggle").hidden, true);
  assert.equal(f.get("transcript").hidden, true);
  assert.equal(f.get("transcript-text").textContent, "");
  f.get("day").value = "2026-09-11";
  f.get("day").emit("change");
  await f.settle();
  assert.equal(f.get("transcript-toggle").hidden, false);
  assert.equal(f.get("transcript-toggle").disabled, false);
  assert.equal(f.get("transcript-availability").hidden, true);
  assert.equal(f.get("transcript-text").textContent, "Choose a clip to see its transcript.");
});

test("autoplay hands off a prepared clip without reloading it and immediately prepares the following clip", async () => {
  const f = await playerFixture();
  f.get("autoplay").click();
  f.select(0);
  const [first, second] = f.players;
  assert.match(second.src, /call-1\.m4a$/);
  second.duration = 7;
  second.emit("loadedmetadata");
  assert.equal(f.get("seek").disabled, true, "standby metadata must not update current controls");
  const loads = second.loads;
  f.finish(first);
  assert.equal(f.active(), second);
  assert.equal(second.loads, loads);
  assert.equal(f.get("seek").max, 7);
  assert.equal(f.get("seek").disabled, false);
  assert.match(first.src, /call-2\.m4a$/);
  first.emit("pause");
  first.emit("error");
  first.emit("ended");
  assert.equal(f.get("play").getAttribute("aria-label"), "Pause selected clip");
  assert.equal(f.get("player-message").textContent, "");
  assert.equal(f.active(), second, "late standby events must not advance playback");
  f.finish(second);
  assert.equal(f.active(), first);
  assert.match(first.src, /call-2\.m4a$/);
  first.emit("pause");
  assert.equal(f.get("play").getAttribute("aria-label"), "Pause selected clip", "a queued pause from an earlier clip must not change the playing state");
  f.get("play").click();
  first.emit("play");
  assert.equal(f.get("play").getAttribute("aria-label"), "Play selected clip", "a queued play must not change the paused state");
  f.get("seek").value = 3;
  f.get("seek").emit("input");
  // Metadata for this active clip arrives after its preload was cleared.
  first.duration = 8;
  first.emit("loadedmetadata");
  f.get("seek").emit("input");
  assert.equal(first.currentTime, 3);
  f.get("play").click();
  assert.equal(f.active(), first);
});

test("autoplay off does not preload or advance, and toggling it off cancels the pending clip", async () => {
  const f = await playerFixture();
  f.select(0);
  assert.equal(f.players[1].src, null);
  f.get("autoplay").click();
  assert.match(f.players[1].src, /call-1\.m4a$/);
  f.get("autoplay").click();
  assert.equal(f.players[1].src, null);
  f.finish(f.players[0]);
  assert.equal(f.active(), undefined);
});

test("jumping to a different clip cancels the previous preload; the last clip ends normally", async () => {
  const f = await playerFixture();
  f.get("autoplay").click();
  f.select(0);
  f.select(2);
  assert.match(f.active().src, /call-2\.m4a$/);
  assert.match(f.players.find(player => player.paused).src, /call-3\.m4a$/);
  f.finish(f.active());
  assert.match(f.active().src, /call-3\.m4a$/);
  assert.equal(f.players.find(player => player.paused).src, null);
  f.finish(f.active());
  assert.equal(f.active(), undefined);
});

test("changing days clears both players and cannot reuse a clip from the old day", async () => {
  const f = await playerFixture();
  f.get("autoplay").click();
  f.select(0);
  f.get("day").value = "2026-09-10";
  f.get("day").emit("change");
  assert.ok(f.players.every(player => player.paused && !player.src));
  await new Promise(resolve => setImmediate(resolve));
  f.select(0);
  assert.match(f.active().src, /2026-09-10\/call-0\.m4a$/);
  assert.match(f.players.find(player => player.paused).src, /2026-09-10\/call-1\.m4a$/);
});

test("a failed standby download falls back to loading the next clip normally", async () => {
  const f = await playerFixture();
  f.get("autoplay").click();
  f.select(0);
  const first = f.active();
  f.players[1].error = { code: 2 };
  f.players[1].emit("error");
  assert.equal(f.get("player-message").textContent, "");
  f.finish(first);
  assert.equal(f.active(), first);
  assert.match(first.src, /call-1\.m4a$/);
});

test("a rejected play request from a previous selection cannot overwrite the new clip's status", async () => {
  const f = await playerFixture();
  const first = f.players[0];
  let reject;
  first.play = () => new Promise((_, fail) => { reject = fail; });
  f.select(0);
  first.play = Element.prototype.play;
  f.select(1);
  reject(new Error("Previous selection failed"));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(f.get("player-message").textContent, "");
  assert.match(f.active().src, /call-1\.m4a$/);
});


test("September 18 autoplay survives a rejected handoff within the first ten clips", async () => {
  const manifest = JSON.parse(readFileSync(new URL("../public/records/openmhz/openmhz-afpd-car-to-car-2026-09-18/calls.json", import.meta.url), "utf8"));
  const calls = manifest.calls.sort((a, b) => a.epoch - b.epoch).slice(0, 20);
  const f = await playerFixture(calls);
  const [first, second] = f.players;
  let rejected = false;
  second.play = function () {
    if (this.src.endsWith(calls[9].original_filename)) {
      rejected = true;
      return Promise.reject(Object.assign(new Error("Playback permission belongs to another element"), { name: "NotAllowedError" }));
    }
    return Element.prototype.play.call(this);
  };
  f.get("autoplay").click();
  f.select(0);
  for (let i = 0; i < calls.length; i++) {
    await new Promise(resolve => setImmediate(resolve));
    const player = f.active();
    assert.ok(player, `clip ${i + 1} must be playing`);
    assert.ok(player.src.endsWith(calls[i].original_filename));
    assert.equal(f.get("player-message").textContent, "");
    if (i >= 9) assert.equal(player, first, "retain the permitted player after recovery");
    f.finish(player);
  }
  assert.equal(rejected, true);
  assert.equal(f.active(), undefined, "stop normally at the end of the sequence");
});


test("staging uses one element for autoplay, clip jumps, pause, and day reset", async () => {
  const f = await playerFixture(undefined, "staging-afpd-tracker.ericseamonsdeveloper.workers.dev");
  assert.equal(f.players.length, 1, "no standby audio element should be created");
  const player = f.players[0];
  f.get("autoplay").click(); f.select(0);
  for (let i = 1; i < 4; i++) {
    f.finish(player);
    assert.equal(f.active(), player);
    assert.match(player.src, new RegExp(`call-${i}\\.m4a$`));
  }
  f.select(1);
  assert.equal(f.active(), player);
  assert.match(player.src, /call-1\.m4a$/);
  f.get("play").click();
  assert.equal(player.paused, true);
  f.get("play").click();
  assert.equal(f.active(), player);
  f.get("autoplay").click();
  f.finish(player);
  assert.match(player.src, /call-1\.m4a$/, "autoplay off must not advance");
  f.get("day").value = "2026-09-10"; f.get("day").emit("change");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(player.src, null);
  assert.equal(player.paused, true);
  f.select(0);
  assert.equal(f.active(), player);
  assert.match(player.src, /2026-09-10\/call-0\.m4a$/);
});

test("staging prefetches the September 18 problem sequence on one player and survives a backward jump", async () => {
  const manifest = JSON.parse(readFileSync(new URL("../public/records/openmhz/openmhz-afpd-car-to-car-2026-09-18/calls.json", import.meta.url), "utf8"));
  const calls = manifest.calls.sort((a, b) => a.epoch - b.epoch).slice(0, 15);
  const f = await playerFixture(calls, "staging-afpd-tracker.ericseamonsdeveloper.workers.dev", "2026-09-18");
  const player = f.players[0];
  f.get("autoplay").click();
  f.select(3);
  await f.settle();
  for (let index = 4; index <= 7; index++) {
    assert.ok(f.fetchedAudio.at(-1).endsWith(calls[index].original_filename));
    f.finish(player);
    assert.equal(f.active(), player);
    assert.ok(f.sourceFor(player).endsWith(calls[index].original_filename));
    await f.settle();
  }
  assert.match(f.get("current").textContent, /5:08:32 AM · Clip 8$/);

  f.select(5);
  assert.equal(f.active(), player);
  assert.ok(f.sourceFor(player).endsWith(calls[5].original_filename));
  assert.match(f.get("current").textContent, /5:08:10 AM · Clip 6$/);
  await f.settle();
  f.finish(player);
  assert.match(f.get("current").textContent, /5:08:26 AM · Clip 7$/);
  await f.settle();
  f.finish(player);
  assert.match(f.get("current").textContent, /5:08:32 AM · Clip 8$/);
  assert.equal(f.players.length, 1);
  assert.equal(f.get("player-message").textContent, "");
  assert.ok(f.revokedUrls.length > 0, "consumed Blob URLs should be released");
});

test("production uses one player and falls back to the original clip URL when byte prefetching fails", async () => {
  const f = await playerFixture(undefined, "afpd-accountability.com");
  assert.equal(f.players.length, 1, "production should use the tested single-player path");
  const player = f.players[0];
  f.failedAudio.add("/records/openmhz/2026-09-11/call-1.m4a");
  f.get("autoplay").click();
  f.select(0);
  await f.settle();
  f.finish(player);
  assert.equal(f.active(), player);
  assert.match(player.src, /2026-09-11\/call-1\.m4a$/);
  assert.equal(f.get("player-message").textContent, "");
});

test("missing, invalid, and unavailable date links select and expose the latest available day", async () => {
  for (const search of ["", "?date=nonsense", "?date=2026-02-30", "?date=2026-09-09"]) {
    const f = await playerFixture(undefined, undefined, "2026-10-19", search);
    assert.equal(f.get("month").value, "2026-10");
    assert.equal(f.get("day").value, "2026-10-19");
    assert.equal(f.window.location.search, "?date=2026-10-19");
    assert.match(f.get("status").textContent, /October 19, 2026/);
    assert.equal(f.replacements.length, 1);
    assert.equal(f.window.history.state.preserved, true);
    assert.equal(f.active(), undefined);
  }
});

test("a shared older date selects its month and clips without rewriting a valid URL", async () => {
  const f = await playerFixture(undefined, undefined, "2026-10-19", "?date=2026-09-10&other=keep#clips");
  assert.equal(f.get("month").value, "2026-09");
  assert.equal(f.get("day").value, "2026-09-10");
  assert.match(f.get("status").textContent, /September 10, 2026/);
  assert.equal(f.replacements.length, 0);
  f.select(0);
  assert.match(f.active().src, /2026-09-10\/call-0\.m4a$/);
});

test("month and day changes update the URL while retaining other parameters and the fragment", async () => {
  const f = await playerFixture(undefined, undefined, "2026-10-19", "?other=keep#clips");
  f.get("month").value = "2026-09";
  f.get("month").emit("change");
  await f.settle();
  assert.equal(f.get("day").value, "2026-09-10");
  assert.equal(f.window.location.searchParams.get("date"), "2026-09-10");
  f.get("month").value = "2026-10";
  f.get("month").emit("change");
  await f.settle();
  assert.equal(f.window.location.searchParams.get("date"), "2026-10-19");
  assert.equal(f.window.location.searchParams.get("other"), "keep");
  assert.equal(f.window.location.hash, "#clips");
  assert.equal(f.active(), undefined);
  const sameMonth = await playerFixture();
  sameMonth.get("day").value = "2026-09-10";
  sameMonth.get("day").emit("change");
  await sameMonth.settle();
  assert.equal(sameMonth.window.location.search, "?date=2026-09-10");
});


test("radio IDs appear in clip rows and player, and disappear for missing IDs and day resets", async () => {
  const calls = [
    { epoch: 1789100000, displayed_seconds: 5, original_filename: "one.m4a", radio_ids: ["14590123"], srcList: [{ src: 14590123 }] },
    { epoch: 1789100010, displayed_seconds: 5, original_filename: "two.m4a", srcList: [{ src: "14590123" }, { src: "14590107" }] },
    { epoch: 1789100020, displayed_seconds: 5, original_filename: "none.m4a" },
    { epoch: 1789100030, displayed_seconds: 5, original_filename: "invalid.m4a", radio_ids: [0, -1, "", null] }
  ];
  const f = await playerFixture(calls, undefined, "2026-09-11", "", false);
  const row = i => f.get("clips").children[i].children[0];
  assert.equal(f.get("current-radio-ids").hidden, true);
  assert.equal(f.get("clips").children[0].children[1].textContent, "Radio ID: 14590123");
  assert.match(row(0).getAttribute("aria-label"), /Radio ID: 14590123/);
  assert.equal(f.get("clips").children[1].children[1].textContent, "Radio IDs: 14590123, 14590107");
  for (const i of [2, 3]) {
    assert.equal(row(i).children[0].children.length, 2, "no additional row content without a valid ID");
    assert.doesNotMatch(row(i).getAttribute("aria-label"), /Radio ID/);
  }
  f.select(0);
  assert.equal(f.get("current-radio-ids").textContent, "Radio ID: 14590123");
  assert.equal(f.get("current-radio-ids").hidden, false);
  assert.equal(f.get("transcript").hidden, true, "IDs do not depend on transcript visibility");
  f.select(1);
  assert.equal(f.get("current-radio-ids").textContent, "Radio IDs: 14590123, 14590107");
  f.select(2);
  assert.equal(f.get("current-radio-ids").hidden, true);
  assert.equal(f.get("current-radio-ids").textContent, "");
  f.select(0);
  f.get("day").value = "2026-09-10";
  f.get("day").emit("change");
  await f.settle();
  assert.equal(f.get("current-radio-ids").hidden, true);
  assert.equal(f.get("current-radio-ids").textContent, "");
});


test("confirmed names follow the date in rows, accessible labels and the player", async () => {
  const calls = [
    { epoch: 1789100000, displayed_seconds: 5, original_filename: "known.m4a", radio_ids: ["14590098"] },
    { epoch: 1789100010, displayed_seconds: 5, original_filename: "mixed.m4a", radio_ids: ["14590098", "14590026"] }
  ];
  const associations = { schema_version: 2, days: {
    "2026-09-11": { "14590098": { name: "Greg B. Mecham", status: "confirmed", evidence_days: 10 } },
    "2026-09-10": { "14590026": { name: "Different dated association", status: "single-day", evidence_days: 1 } }
  } };
  const f = await playerFixture(calls, undefined, "2026-09-11", "", true, associations);
  const row = i => f.get("clips").children[i].children[0];
  const ids = f.get("clips").children[0].children[1];
  assert.equal(ids.children[1].children[1].textContent, " · Greg B. Mecham");
  assert.equal(ids.children[1].children[2].textContent, " · Confirmed for this date");
  assert.equal(ids.children[1].children[0].tag, "strong");
  assert.match(row(0).getAttribute("aria-label"), /Greg B. Mecham/);
  assert.match(row(1).getAttribute("aria-label"), /14590098 · Greg B. Mecham · Confirmed for this date, 14590026/);
  f.select(0);
  assert.equal(f.get("current-radio-ids").textContent, ids.textContent);
  f.get("day").value = "2026-09-10";
  f.get("day").emit("change");
  await f.settle();
  assert.equal(f.get("current-radio-ids").hidden, true);
  assert.equal(f.get("clips").children[0].children[1].textContent, "Radio ID: 14590098");
  f.select(1);
  assert.match(f.get("current-radio-ids").textContent, /14590026 · Different dated association · Single-day association/);
});

test("missing or invalid associations leave IDs bold and playback available", async () => {
  for (const associations of [null, { schema_version: 99, days: {} }, new Error("Unavailable")]) {
    const f = await playerFixture([
      { epoch: 1789100000, displayed_seconds: 5, original_filename: "known.m4a", radio_ids: ["14590098"] }
    ], undefined, "2026-09-11", "", true, associations);
    f.select(0);
    const ids = f.get("current-radio-ids");
    assert.equal(ids.textContent, "Radio ID: 14590098");
    assert.equal(ids.children[1].children[0].tag, "strong");
    assert.ok(f.active());
  }
});

test("combined dated evidence retains old uncertain rows, explicit confirmations and all candidates", () => {
  const { days, associations } = JSON.parse(readFileSync(new URL("../public/records/openmhz/officer-associations.json", import.meta.url), "utf8"));
  assert.ok(days["2026-09-24"]["14590100"].some(e => e.name === "Sammantha J. Halladay"));
  assert.equal(days["2026-09-17"]?.["14590045"],undefined);
  assert.ok(associations["14590045"].some(e=>e.name === "Delton L. Choates"));
  assert.equal(days["2026-10-25"]?.["14590313"],undefined);
  assert.ok(associations["14590313"].some(e=>e.name === "Delton L. Choates"));
  assert.equal(days["2026-10-27"]["14590023"][0].status, "confirmed");
  assert.equal(days["2026-10-30"]["14590221"][0].status, "confirmed");
  assert.equal(days["2026-10-30"]["14590221"][0].name, "Sammantha J. Halladay");
  assert.equal(days["2026-10-30"]["14590221"][0].evidence_days, associations["14590221"][0].evidence_days);
  assert.equal(associations["14590221"][0].status,"strong","the existing production strong association is preserved independently of dated confirmation");
});

test("association information opens by hover, focus and tap without playing the clip", async () => {
  const f = await playerFixture([
    { epoch: 1789100000, displayed_seconds: 5, original_filename: "known.m4a", radio_ids: ["14590098"] }
  ], undefined, "2026-09-11", "", true, { schema_version: 2, days: {
    "2026-09-11": { "14590098": { name: "Greg B. Mecham", status: "strong", evidence_days: 10, evidence_dates: ["2026-09-12"] } }
  } });
  const identity = f.get("clips").children[0].children[1];
  const info = identity.children[1].children[3];
  const [button, popup] = info.children;
  assert.equal(popup.hidden, true);
  assert.equal(popup.children[1].href, "/police-radio-resources/#radio-id-14590098");
  info.emit("mouseenter");
  assert.equal(popup.hidden, false);
  assert.match(popup.textContent, /on 10 dates/);
  assert.match(popup.textContent, /not been confirmed for September 11/);
  info.emit("mouseleave");
  assert.equal(popup.hidden, true);
  button.focus();
  assert.equal(button.getAttribute("aria-expanded"), "true");
  button.click();
  info.emit("mouseleave");
  assert.equal(popup.hidden, false, "tap pins the information open");
  info.emit("keydown", { key: "Escape" });
  assert.equal(popup.hidden, true, "Escape must not reopen on focus");
  button.click();
  assert.equal(popup.hidden, false);
  button.click();
  assert.equal(popup.hidden, true);
  assert.equal(f.active(), undefined, "information controls do not start playback");
});

test("historical holds stay documented while conflicting candidates are excluded from display", () => {
  const data = JSON.parse(readFileSync(new URL("../public/records/openmhz/officer-associations.json", import.meta.url), "utf8"));
  const source = JSON.parse(readFileSync(new URL("../data/officer-association-evidence.json", import.meta.url), "utf8"));
  const review = JSON.parse(readFileSync(new URL("../findings/2026-10-27-radio-officer-label-review.json", import.meta.url), "utf8"));
  assert.equal(review.coverage.length, 48);
  assert.equal(review.coverage.reduce((sum, day) => sum + day.transcripts_screened, 0), 12298);
  assert.equal(Object.values(source.withheld_dates).flat().length, 23);
  assert.deepEqual(data.withheld_dates,JSON.parse(readFileSync(new URL("../data/production-officer-association-baseline.json",import.meta.url),"utf8")).withheld_dates);
  assert.ok(!data.days["2026-09-13"]?.["14590313"]?.some(e => e.name === "Charles (unresolved)"));
  assert.ok(!data.days["2026-10-22"]?.["14590027"]?.some(e => e.name === "Anthony S. Neil"));
  assert.ok(source.associations.some(e => e.officer_id === "anthony-s-neil" && e.radio_id === "14590027"));
});

test("download link follows the loaded date and hides when transcripts are disabled", async () => {
  const f = await playerFixture(undefined, undefined, "2026-10-21", "", date => date !== "2026-09-10");
  const link = f.get("transcript-download");
  assert.equal(link.hidden, false);
  assert.equal(link.getAttribute("download"), "afpd-car-to-car-transcript-2026-10-21.txt");
  assert.equal(link.getAttribute("href"), "/records/openmhz/2026-10-21/afpd-car-to-car-transcript-2026-10-21.txt");
  assert.equal(f.get("transcript-toggle").hidden, false);
  f.get("day").value = "2026-09-10";
  f.get("day").emit("change");
  assert.equal(link.hidden, true);
  assert.equal(link.getAttribute("href"), null);
  await f.settle();
  assert.equal(link.hidden, true);
  assert.equal(link.getAttribute("download"), null);
  assert.equal(link.getAttribute("href"), null);
  assert.equal(f.get("transcript-toggle").hidden, true);
  f.get("day").value = "2026-10-21";
  f.get("day").emit("change");
  await f.settle();
  assert.equal(link.hidden, false);
  assert.equal(link.getAttribute("download"), "afpd-car-to-car-transcript-2026-10-21.txt");
  assert.equal(link.getAttribute("href"), "/records/openmhz/2026-10-21/afpd-car-to-car-transcript-2026-10-21.txt");
  f.get("day").value = "unavailable";
  f.get("day").emit("change");
  await f.settle();
  assert.equal(link.hidden, true);
  assert.equal(link.getAttribute("href"), null);
});


test("904 IDs show Dispatch without person associations in rows, labels and current clip", async () => {
  const f = await playerFixture([
    { epoch: 1789100000, displayed_seconds: 2, original_filename: "dispatch.m4a", radio_ids: [9040011, "9040007", 14590400] },
    { epoch: 1789100010, displayed_seconds: 2, original_filename: "source-list.m4a", srcList: [{ src: 9040013 }] }
  ], undefined, "2026-09-11", "", false, { schema_version: 2, days: { "2026-09-11": {
    "9040011": { name: "Must not appear", status: "confirmed" },
    "14590400": { name: "Field Officer", status: "confirmed" }
  } } });
  const row = f.get("clips").children[0], ids = row.children[1];
  assert.match(ids.textContent, /9040011 · Dispatch/);
  assert.match(ids.textContent, /9040007 · Dispatch/);
  assert.match(ids.textContent, /14590400 · Field Officer · Confirmed for this date/);
  assert.equal(ids.children[1].children.length, 2, "dispatch has only its numeric ID and role label");
  assert.equal(ids.children[3].children.length, 2);
  assert.doesNotMatch(ids.textContent, /Must not appear/);
  assert.match(row.children[0].getAttribute("aria-label"), /9040011 · Dispatch/);
  f.select(0); await f.settle();
  assert.match(f.get("current-radio-ids").textContent, /9040011 · Dispatch/);
  assert.match(f.get("clips").children[1].children[1].textContent, /9040013 · Dispatch/);
  f.get("day").value = "2026-09-10"; f.get("day").emit("change"); await f.settle();
  assert.match(f.get("clips").children[0].children[1].textContent, /9040011 · Dispatch/);
});


test("progress counts nonblank transcripts and explicit approvals separately across days", async () => {
  const calls = [
    { transcript: "Approved", validated: true },
    { transcript: "AI draft", validated: false },
    { transcript: "  ", validated: "true" },
    { transcript: null },
    { transcript: 42 },
    {}
  ].map((call, i) => ({ ...call, epoch: 1789100000 + i * 10,
    displayed_seconds: 5, original_filename: `count-${i}.m4a` }));
  const f = await playerFixture(calls);
  const transcribed = f.get("transcription-count"), verified = f.get("verification-count");
  const progress = f.get("review-progress");
  assert.equal(f.get("progress-date").textContent, "for 09/11/2026");
  assert.equal(transcribed.textContent, "2 / 6");
  assert.equal(verified.textContent, "1 / 6");
  assert.equal(progress.hidden, false);
  calls[0].validated = false;
  calls[1].transcript = "";
  f.get("day").value = "2026-09-10";
  f.get("day").emit("change");
  assert.equal(progress.hidden, true);
  assert.equal(f.get("progress-date").textContent, "");
  assert.equal(transcribed.textContent, "");
  assert.equal(verified.textContent, "");
  await f.settle();
  assert.equal(f.get("progress-date").textContent, "for 09/10/2026");
  assert.equal(transcribed.textContent, "1 / 6");
  assert.equal(verified.textContent, "0 / 6");
  assert.equal(progress.hidden, false);
});

test("an empty day displays zero out of zero for both progress counts", async () => {
  const f = await playerFixture([]);
  assert.equal(f.get("transcription-count").textContent, "0 / 0");
  assert.equal(f.get("verification-count").textContent, "0 / 0");
});

test('current shared schema carries a two-date possible association on 6001',async()=>{
 const associations={schema_version:4,profiles:{},days:{},associations:{'14590026':[{officer_id:'one',name:'Two Date Officer',status:'possible',evidence_days:2,evidence_dates:['2026-09-09','2026-09-10']}]}};
 const f=await playerFixture([{epoch:1789100000,displayed_seconds:2,original_filename:'one.m4a',radio_ids:[14590026]}],undefined,'2026-09-11','',false,associations);
 assert.match(f.get('clips').children[0].children[1].textContent,/Two Date Officer · Possible association/);
 f.select(0);await f.settle();assert.match(f.get('current-radio-ids').textContent,/Two Date Officer · Possible association/);
});

test("a one-day possible label shows its evidence date and yields to the confirmed day", async () => {
  const radio = "14590026";
  const officer = { officer_id: "one", name: "One Day Officer", evidence_days: 1, evidence_dates: ["2026-09-10"] };
  const associations = {
    schema_version: 4,
    days: { "2026-09-10": { [radio]: [{ ...officer, status: "confirmed" }] } },
    associations: { [radio]: [{ ...officer, status: "possible" }] }
  };
  const calls = [{ epoch: 1789100000, displayed_seconds: 2, original_filename: "one.m4a", radio_ids: [radio] }];
  const f = await playerFixture(calls, undefined, "2026-09-11", "", true, associations);
  const identity = f.get("clips").children[0].children[1];
  assert.match(identity.textContent, /One Day Officer · Possible association/);
  const popup = identity.children[1].children[3].children[1];
  assert.match(popup.textContent, /on 1 date\./);
  assert.match(popup.textContent, /Evidence dates: 2026-09-10/);
  f.get("day").value = "2026-09-10";
  f.get("day").emit("change");
  await f.settle();
  assert.match(f.get("clips").children[0].textContent, /One Day Officer · Confirmed for this date/);
});

test("pair confirmation carries to an unreviewed date without labeling its clips confirmed", async () => {
  const f = await playerFixture([
    { epoch: 1789100000, displayed_seconds: 5, original_filename: "known.m4a", radio_ids: ["14590104"] }
  ], undefined, "2026-09-11", "", true, { schema_version: 4, days: {}, associations: {
    "14590104": [{officer_id:"jaclyn-g-strong", name:"Jaclyn G. Strong", status:"confirmed-association", confirmed:true, display_eligible:true, evidence_days:1, evidence_dates:["2026-10-04"]},
      {name:"CSV-only candidate",status:"possible",display_eligible:false}]
  } });
  const text=f.get("clips").children[0].textContent;
  assert.match(text,/Jaclyn G\. Strong · Personally confirmed association/);
  assert.doesNotMatch(text,/Confirmed for this date|CSV-only candidate/);
});

test("a confirmed day overrides another officer's strong association and a historical hold, then returns to the usual identity", async () => {
  const associations={schema_version:4,withheld_dates:{'2026-09-11':['14590104']},days:{'2026-09-11':{'14590104':[{officer_id:'two',name:'Confirmed Officer',status:'confirmed'}]}},associations:{'14590104':[{officer_id:'one',name:'Usual Officer',status:'strong',evidence_days:8},{officer_id:'three',name:'Possible Officer',status:'possible',evidence_days:2}]}};
  const f=await playerFixture([{epoch:1789100000,displayed_seconds:5,original_filename:'known.m4a',radio_ids:['14590104']}],undefined,'2026-09-11','',true,associations);
  assert.match(f.get('clips').children[0].textContent,/Confirmed Officer · Confirmed for this date/);
  assert.doesNotMatch(f.get('clips').children[0].textContent,/Usual Officer|Possible Officer/);
  f.get('day').value='2026-09-10';f.get('day').emit('change');await f.settle();
  assert.match(f.get('clips').children[0].textContent,/Usual Officer · Strong association/);
  assert.doesNotMatch(f.get('clips').children[0].textContent,/Confirmed Officer|Possible Officer/);
});

test("two accepted possible identities can render together without a strong identity", async () => {
  const associations={schema_version:4,days:{},associations:{'14590104':[{officer_id:'one',name:'First Officer',status:'possible',evidence_days:2},{officer_id:'two',name:'Second Officer',status:'possible',evidence_days:3}]}};
  const f=await playerFixture([{epoch:1789100000,displayed_seconds:5,original_filename:'known.m4a',radio_ids:['14590104']}],undefined,'2026-09-11','',true,associations);
  assert.match(f.get('clips').children[0].textContent,/First Officer · Possible association/);
  assert.match(f.get('clips').children[0].textContent,/Second Officer · Possible association/);
});

test("known unavailable audio uses placeholder, labels persist and autoplay returns to normal transcription", async () => {
  const calls = [
    { epoch: 1789100000, displayed_seconds: 8, original_filename: "missing.m4a",
      media_url: "https://media2.openmhz.com/original.m4a", audio_status: "unavailable",
      playback_url: "/records/openmhz/place-holder-audio.m4a", transcript: "Must not display" },
    { epoch: 1789100010, displayed_seconds: 5, original_filename: "normal.m4a", transcript: "Normal transcript." }
  ];
  const f = await playerFixture(calls, "afpd-accountability.com");
  const row = f.get("clips").children[0];
  assert.equal(row.children.at(-1).textContent, "Original audio unavailable");
  f.select(0);
  assert.equal(f.sourceFor(f.active()), calls[0].playback_url);
  assert.match(f.get("current").textContent, /Original audio unavailable/);
  assert.equal(f.get("transcript-toggle").hidden, true);
  assert.equal(f.get("transcript").hidden, true);
  assert.equal(f.get("transcription-count").textContent, "1 / 1");
  f.get("autoplay").click();
  await f.settle();
  f.finish(f.active());
  assert.match(f.sourceFor(f.active()), /normal.m4a$/);
  assert.equal(f.get("transcript-toggle").hidden, false);
  f.get("transcript-toggle").click();
  assert.equal(f.get("transcript-text").textContent, "Normal transcript.");
  assert.equal(row.children.at(-1).textContent, "Original audio unavailable");
});

test("date exclusions show the compiled fallback or just the radio ID, while clip and day confirmations win", async () => {
  const date = "2026-09-11", id = "14590104", empty = "14590221", confirmed = "14590067", held = "14590081";
  const clip = "dcfems-6001-1789100000.m4a", ordinary = "dcfems-6001-1789100010.m4a";
  const strong = { officer_id: "usual", name: "Usual Officer", status: "strong" };
  const associations = {
    schema_version: 4,
    days: { [date]: { [confirmed]: [{ officer_id: "usual", name: "Usual Officer", status: "confirmed" }] } },
    withheld_dates: { [date]: [confirmed, held] },
    associations: { [id]: [strong], [empty]: [strong], [confirmed]: [strong] },
    association_exclusions: { [date]: {
      [id]: { excluded_officer_ids: ["usual"], associations: [{ officer_id: "other", name: "Fallback Officer", status: "possible", evidence_days: 1 }] },
      [empty]: { excluded_officer_ids: ["usual"], associations: [] },
      [confirmed]: { excluded_officer_ids: ["usual"], associations: [] },
      [held]: { excluded_officer_ids: ["usual"], associations: [{ officer_id: "other", name: "Held Fallback", status: "possible" }] }
    } },
    clip_overrides: { [clip]: {
      [id]: { officer_id: "usual", name: "Usual Officer", status: "confirmed-clip" },
      [confirmed]: { officer_id: "other", name: "Override Officer", status: "confirmed-clip" }
    } }
  };
  const calls = [clip, ordinary].map((original_filename, index) => ({
    epoch: 1789100000 + index * 10, displayed_seconds: 5, original_filename, radio_ids: [id, empty, confirmed, held]
  }));
  const f = await playerFixture(calls, undefined, date, "", true, associations);
  const [first, second] = f.get("clips").children;
  assert.match(first.textContent, /14590104 · Usual Officer · Confirmed for this clip/);
  assert.match(first.textContent, /14590067 · Override Officer · Confirmed for this clip/);
  assert.match(second.textContent, /14590104 · Fallback Officer · Possible association/);
  assert.match(second.textContent, /14590221,/);
  assert.match(second.textContent, /14590067 · Usual Officer · Confirmed for this date/);
  const images = node => node.children.flatMap(child => child.tag === "img" ? [child] : images(child));
  assert.deepEqual(images(first).map(image => image.src), [
    "/officer-photos/thumbnails/usual-thumbnail.webp",
    "/officer-photos/thumbnails/other-thumbnail.webp"
  ]);
  assert.deepEqual(images(second).map(image => image.src), [
    "/officer-photos/thumbnails/usual-thumbnail.webp"
  ]);
  assert.equal(images(first)[0].loading, "lazy");
  images(first)[0].emit("error");
  assert.equal(images(first)[0].hidden, true);
  assert.match(second.textContent, /14590081/);
  assert.doesNotMatch(second.textContent, /Held Fallback/);
  f.get("day").value = "2026-09-10";
  f.get("day").emit("change");
  await f.settle();
  assert.match(f.get("clips").children[1].textContent, /14590104 · Usual Officer · Strong association/);
  assert.doesNotMatch(f.get("clips").children[1].textContent, /Fallback Officer/);
});

test("clip confirmation takes priority on a shared date and both popups show the shared evidence", async () => {
  const date = "2026-09-11", shared = "14590343", other = "14590043";
  const filename = "dcfems-6001-1789100000.m4a";
  const entry = { name: "Test Officer", status: "strong" };
  const associations = {
    schema_version: 4,
    shared_radio_use: { [date]: { [shared]: [
      { name: "First Officer", talkgroup: 5922, clips: [1275, 1302], evidence: "Uses their own call sign.", source_url: "https://openmhz.com/system/dcfems?clip=1275" },
      { name: "Second Officer", talkgroup: 6001, clips: [240], evidence: "Answers a question addressed to them.", source_url: "https://openmhz.com/system/dcfems?clip=240" }
    ] } },
    days: { [date]: { [shared]: [{ ...entry, status: "confirmed" }], [other]: [{ ...entry, status: "confirmed" }] } },
    associations: { [shared]: [entry], [other]: [entry] },
    clip_overrides: { [filename]: { [shared]: { name: "First Officer", status: "confirmed-clip", note: "The call sign identifies the first officer." } } }
  };
  const calls = [filename, "ordinary.m4a"].map((original_filename, index) => ({
    epoch: 1789100000 + index * 10, displayed_seconds: 5, original_filename, radio_ids: [shared, other]
  }));
  const f = await playerFixture(calls, undefined, date, "", true, associations);
  for (const [index, row] of f.get("clips").children.entries()) {
    const confirmed = index === 0;
    const sharedId = row.children[1].children[1];
    const [, names, status, info] = sharedId.children;
    assert.equal(names.className, "radio-officer-name");
    assert.equal(names.textContent, confirmed ? " · First Officer" : " · First Officer · Second Officer");
    assert.equal(status.className, "radio-association-status");
    assert.equal(status.textContent, confirmed ? " · Confirmed for this clip" : " · Shared Use");
    const [button, popup] = info.children;
    assert.equal(button.className, "radio-info-button");
    assert.equal(popup.hidden, true);
    info.emit("mouseenter");
    assert.equal(popup.hidden, false);
    button.click();
    assert.equal(popup.hidden, false);
    if (confirmed) {
      assert.match(popup.textContent, /The call sign identifies the first officer/);
      assert.match(popup.textContent, /separate instances of the listed officers using this radio on September 11, 2026/);
    } else {
      assert.match(popup.textContent, /leaves the speaker in this clip unspecified/);
    }
    assert.match(popup.children[1].textContent, /First Officer · Law 2 clips 1275, 1302. Uses their own call sign/);
    assert.match(popup.children[2].textContent, /Second Officer · Car-to-Car clip 240. Answers a question/);
    assert.equal(popup.children[2].children[2].href, "https://openmhz.com/system/dcfems?clip=240");
    assert.equal(popup.children[3].href, `/police-radio-resources/#shared-radio-${date}-${shared}`);
    button.click();
    assert.equal(popup.hidden, true);
    assert.match(row.textContent, /14590043 · Test Officer · Confirmed for this date/);
    assert.match(row.children[0].getAttribute("aria-label"), confirmed
      ? /14590343 · First Officer · Confirmed for this clip, 14590043/
      : /14590343 · First Officer · Second Officer · Shared Use, 14590043/);
  }
  f.select(0);
  assert.match(f.get("current-radio-ids").textContent, /14590343 · First Officer · Confirmed for this clip/);
  f.select(1);
  assert.match(f.get("current-radio-ids").textContent, /14590343 · First Officer · Second Officer · Shared Use/);
  f.get("day").value = "2026-09-10";
  f.get("day").emit("change");
  await f.settle();
  assert.match(f.get("clips").children[0].textContent, /14590343 · First Officer · Confirmed for this clip/);
  assert.match(f.get("clips").children[1].textContent, /14590343 · Test Officer · Strong association/);
});

test("clip links filter both talkgroups, preserve archive numbers, and limit autoplay and downloads", async () => {
  const calls = Array.from({ length: 5 }, (_, index) => ({
    epoch: 1789100000 + index * 10, displayed_seconds: 5,
    original_filename: `call-${index}.m4a`, transcript: `Transcript ${index + 1}`
  })).reverse();
  for (const talkgroup of ["6001", "6036", "5922"]) {
    const f = await playerFixture(calls, undefined, "2026-09-11", `?date=2026-09-11&talkgroup=${talkgroup}&clips=4,2,2,99`, true, null, true);
    assert.equal(f.get("clips").children.length, 2);
    assert.match(f.get("clips").children[0].textContent, /· 2/);
    assert.match(f.get("clips").children[1].textContent, /· 4/);
    assert.equal(f.get("calendar").hidden, true);
    assert.equal(f.get("calendar").picker, undefined);
    assert.equal(f.get("talkgroup").hidden, true);
    assert.match(f.get("heading").textContent, new RegExp(talkgroup));
    const fullDay = new URL(f.get("full-day").href);
    assert.equal(fullDay.searchParams.has("clips"), false);
    assert.equal(fullDay.searchParams.get("date"), "2026-09-11");
    assert.equal(fullDay.searchParams.get("talkgroup"), talkgroup);
    assert.equal(f.get("review-progress").hidden, true);
    assert.equal(f.get("coverage").hidden, true);
    assert.match(f.get("status").textContent, /2 selected clips.*not available: 99/);
    assert.match(f.get("transcript-download").getAttribute("href"), /^blob:/);
    assert.match(f.get("transcript-download").getAttribute("download"), /selected-clips/);
    const download = await f.objectBlobs.get(f.get("transcript-download").getAttribute("href")).text();
    assert.match(download, /Transcript 2/);
    assert.match(download, /Transcript 4/);
    assert.doesNotMatch(download, /Transcript [135]/);
    f.select(0);
    assert.match(f.get("current").textContent, /Clip 2$/);
    assert.match(f.sourceFor(f.active()), /call-1.m4a$/);
    f.get("transcript-toggle").click();
    assert.equal(f.get("transcript-text").textContent, "Transcript 2");
    f.get("autoplay").click();
    await f.settle();
    f.finish(f.active());
    assert.match(f.get("current").textContent, /Clip 4$/);
    assert.match(f.sourceFor(f.active()), /call-3.m4a$/);
    f.finish(f.active());
    assert.equal(f.active(), undefined);
  }
});

test("invalid, missing, and unavailable clip requests never substitute a full or different day", async () => {
  for (const search of [
    "?date=2026-09-11&clips=", "?date=2026-09-11&clips=0,1", "?date=2026-09-11&clips=1,nope",
    "?clips=1", "?date=2026-02-30&clips=1", "?date=2026-09-11&talkgroup=9999&clips=1"
  ]) {
    const f = await playerFixture(undefined, undefined, "2026-09-11", search, true, null, true);
    assert.match(f.get("status").textContent, /link is invalid/);
    assert.equal(f.get("clips").children.length, 0);
    assert.equal(f.get("player-panel").hidden, true);
    assert.equal(f.metadataRequests.length, 0);
  }
  const missing = await playerFixture(undefined, undefined, "2026-09-11", "?date=2026-09-11&clips=999", true, null, true);
  assert.match(missing.get("status").textContent, /0 selected clips.*not available: 999/);
  assert.equal(missing.get("clips").children.length, 0);
  assert.equal(missing.get("player-panel").hidden, true);
  const date = await playerFixture(undefined, undefined, "2026-09-11", "?date=2026-08-01&clips=1", true, null, true);
  assert.match(date.get("status").textContent, /No AFPD Car to Car recordings.*August 1, 2026/);
  assert.equal(date.get("clips").children.length, 0);
  assert.equal(date.window.location.searchParams.get("date"), "2026-08-01");
});


test("6036 deep links load its own archive, preserve clip numbers and switch talkgroups", async () => {
  const calls = Array.from({ length: 3 }, (_, i) => ({ epoch: 1789100000 + i * 10, displayed_seconds: 5, original_filename: `dcfems-6036-${1789100000 + i * 10}.m4a`, transcript: `Clip ${i + 1}` }));
  const f = await playerFixture(calls, "localhost", "2026-09-11", "?talkgroup=6036&date=2026-09-11&clips=2,3", true, null, true);
  assert.equal(f.get("talkgroup").value, "6036");
  assert.match(f.get("heading").textContent, /Car to Car 2 \(6036\)/);
  assert.ok(f.metadataRequests.includes("/records/openmhz/6036-index.json"));
  assert.ok(f.metadataRequests.includes("/records/openmhz/openmhz-afpd-6036-2026-09-11/calls.json"));
  assert.equal(f.metadataRequests.some(url => /law-2|car-to-car/.test(url)), false);
  assert.equal(f.window.location.searchParams.get("talkgroup"), "6036");
  assert.equal(f.get("clips").children.length, 2);
  assert.match(f.get("clips").children[0].textContent, /· 2/);
  assert.match(f.get("transcript-download").getAttribute("download"), /^afpd-6036-transcript-/);
  f.select(0); await f.settle();
  assert.match(f.sourceFor(f.active()), /openmhz-afpd-6036-2026-09-11\/dcfems-6036-/);

  const day = await playerFixture(calls, "localhost", "2026-09-11", "?talkgroup=6036&date=2026-09-11", true, null, true);
  assert.match(day.get("transcript-download").getAttribute("href"), /afpd-6036-transcript-2026-09-11.txt$/);
  day.get("talkgroup").value = "5922"; day.get("talkgroup").emit("change"); await day.settle();
  assert.equal(day.window.location.searchParams.get("talkgroup"), "5922");
  day.get("talkgroup").value = "6036"; day.get("talkgroup").emit("change"); await day.settle();
  assert.equal(day.window.location.searchParams.get("talkgroup"), "6036");
  assert.match(day.get("talkgroup-description").textContent, /second car-to-car/);
  assert.equal(day.get("coverage").hidden, true);
});
