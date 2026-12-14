import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { buildRadioIndex } from "../lib/build-radio-index.js";
import { buildRadioTranscripts } from "../lib/build-radio-transcripts.js";
import { buildLaw2RadioIndex } from "../lib/build-law-2-radio-index.js";
import { radioDateIsPublic } from "../lib/public-radio-publication.js";
import worker from "../src/worker.js";

test("December 8 remains public for both groups while later collected days stay out of builds", t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "radio-publication-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const settingsFile = path.join(directory, "settings.json");
  fs.writeFileSync(settingsFile, JSON.stringify({ days: [
    { date: "2026-12-08", enableTranscription: true },
    { date: "2026-12-09", enableTranscription: true }
  ] }));
  const originals = [];
  for (const [talkgroup, name, prefix] of [[6001, "car-to-car", "afpd-car-to-car"], [5922, "law-2", "law-2"]]) {
    for (const date of ["2026-12-08", "2026-12-09"]) {
      const folder = path.join(directory, `openmhz-afpd-${name}-${date}`);
      fs.mkdirSync(folder);
      // 11:59 p.m. MST is the following UTC date, but still belongs to Dec 8.
      const epoch = Date.parse(`${date}T23:59:00-07:00`) / 1000;
      const data = { date, talkgroup, calls: [{ epoch, displayed_seconds: 1,
        original_filename: "clip.m4a", radio_ids: [date.endsWith("08") ? "14590001" : "14590002"], transcript: "Saved transcript" }] };
      for (const [filename, bytes] of [["calls.json", JSON.stringify(data)], ["clip.m4a", "saved audio"]]) {
        const file = path.join(folder, filename);
        fs.writeFileSync(file, bytes);
        originals.push([file, bytes]);
      }
      fs.writeFileSync(path.join(folder, `${prefix}-transcript-${date}.txt`), "stale export");
    }
  }
  const build = () => {
    const index = buildRadioIndex(directory);
    buildRadioTranscripts(index, directory);
    const law2 = buildLaw2RadioIndex(directory, settingsFile);
    for (const result of [index, law2]) assert.deepEqual(result.days.map(day => day.date), ["2026-12-08"]);
    assert.deepEqual(law2.afpdRadioIds, ["14590001"], "later collection must not change public fallback IDs");
  };
  build();
  // Simulate an automated collector adding another fully downloaded day.
  for (const name of ["car-to-car", "law-2"]) {
    const folder = path.join(directory, `openmhz-afpd-${name}-2026-12-10`);
    fs.mkdirSync(folder);
    fs.writeFileSync(path.join(folder, "calls.json"), JSON.stringify({ date: "2026-12-10", talkgroup: name === "law-2" ? 5922 : 6001, calls: [] }));
  }
  build();
  for (const [file, bytes] of originals) assert.equal(fs.readFileSync(file, "utf8"), bytes);
  for (const [name, prefix] of [["car-to-car", "afpd-car-to-car"], ["law-2", "law-2"]]) {
    assert.equal(fs.existsSync(path.join(directory, `openmhz-afpd-${name}-2026-12-09`, `${prefix}-transcript-2026-12-09.txt`)), false);
    assert.match(fs.readFileSync(path.join(directory, `openmhz-afpd-${name}-2026-12-08`, `${prefix}-transcript-2026-12-08.txt`), "utf8"), /Saved transcript/);
  }
  assert.equal(radioDateIsPublic(6036, "2026-12-09"), true, "other talkgroups are unaffected");
});

test("direct website links cannot serve later calls, transcripts or audio from assets or R2", async () => {
  const env = { ASSETS: { fetch: async () => new Response("asset") },
    RADIO_AUDIO: { head() { throw new Error("must not read unpublished audio"); } } };
  for (const name of ["car-to-car", "law-2"]) {
    for (const suffix of ["calls.json", "transcript.txt", "dcfems-6001-1796832000.m4a"]) {
      for (const method of ["GET", "HEAD"]) {
        const response = await worker.fetch(new Request(`https://example.test/records/openmhz/openmhz-afpd-${name}-2026-12-09/${suffix}`, { method }), env);
        assert.equal(response.status, 404);
        assert.equal(response.headers.get("Cache-Control"), "no-store");
      }
    }
    const response = await worker.fetch(new Request(`https://example.test/records/openmhz/openmhz-afpd-${name}-2026-12-08/calls.json`), env);
    assert.equal(response.status, 200);
  }
  assert.equal((await worker.fetch(new Request("https://example.test/police-radio/"), env)).status, 200);
});
