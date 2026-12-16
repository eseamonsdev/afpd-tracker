import fs from "node:fs";
import path from "node:path";
import { radioDateIsPublic } from "./public-radio-publication.js";

export function unavailableAudio(call) {
  return call.audio_status === "unavailable" &&
    call.playback_url === "/records/openmhz/place-holder-audio.m4a";
}

export function verifiedR2(call, folder) {
  if (call.audio_status === "unavailable") return false;
  const storage = call.audio_storage;
  return storage?.provider === "r2" && storage.verified === true &&
    typeof storage.bucket === "string" && storage.bucket.length > 0 &&
    [`openmhz/${folder}/${call.original_filename}`, `records/openmhz/${folder}/${call.original_filename}`].includes(storage.key) &&
    /^[a-f0-9]{64}$/.test(call.sha256 ?? "") && storage.sha256 === call.sha256 &&
    Number.isInteger(call.size_bytes) && call.size_bytes > 0 && storage.size_bytes === call.size_bytes;
}

// The archive index is derived from manifests; audio files are never modified.
export function buildRadioIndex(directory = "public/records/openmhz", talkgroup = 6001) {
  if (![6001, 6036].includes(talkgroup)) throw new Error("Unsupported car-to-car talkgroup");
  const archive = new RegExp(`^openmhz-afpd-${talkgroup === 6036 ? "6036" : "car-to-car"}-\\d{4}-\\d{2}-\\d{2}$`);
  const days = [];
  const dates = new Set();
  if (fs.existsSync(directory)) {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      if (!archive.test(entry.name)) continue;
      if (!radioDateIsPublic(talkgroup, entry.name.slice(-10))) continue;
      const manifest = path.join(directory, entry.name, "calls.json");
      if (!fs.existsSync(manifest)) continue;
      const data = JSON.parse(fs.readFileSync(manifest, "utf8"));
      if (!/^\d{4}-\d{2}-\d{2}$/.test(data.date) || !entry.name.endsWith(data.date) ||
          (talkgroup === 6036 && Number(data.talkgroup) !== talkgroup) || !Array.isArray(data.calls)) {
        throw new Error(`Invalid radio manifest: ${manifest}`);
      }
      if (dates.has(data.date)) throw new Error(`Duplicate radio date: ${data.date}`);
      if (!data.calls.length) continue;
      const filenames = new Set();
      let audioPending = false;
      const dateFormatter = new Intl.DateTimeFormat("en-CA", {
        timeZone: "America/Denver", year: "numeric", month: "2-digit", day: "2-digit"
      });
      for (const call of data.calls) {
        const filename = call.original_filename;
        if (typeof filename !== "string" || !/^[\w.-]+\.m4a$/.test(filename) ||
            !Number.isFinite(call.epoch) ||
            !Number.isFinite(call.displayed_seconds) || call.displayed_seconds < 0) {
          throw new Error(`Missing audio or invalid call in ${manifest}: ${filename}`);
        }
        if (!unavailableAudio(call) && !fs.existsSync(path.join(directory, entry.name, filename)) && !verifiedR2(call, entry.name)) {
          if (call.audio_downloaded === false && !call.audio_storage) audioPending = true;
          else throw new Error(`Missing audio or invalid call in ${manifest}: ${filename}`);
        }
        if (filenames.has(filename)) throw new Error(`Duplicate audio in ${manifest}: ${filename}`);
        filenames.add(filename);
        if (dateFormatter.format(new Date(call.epoch * 1000)) !== data.date) {
          throw new Error(`Call outside the Mountain Time date in ${manifest}: ${filename}`);
        }
      }
      // Metadata can arrive before audio. Keep unfinished days out of the
      // playable index while allowing other dates and talkgroups to checkpoint.
      if (audioPending) continue;
      dates.add(data.date);
      days.push({ date: data.date, folder: entry.name, count: data.calls.length });
    }
  }
  days.sort((a, b) => b.date.localeCompare(a.date));
  fs.mkdirSync(directory, { recursive: true });
  const index = { timezone: "America/Denver", ...(talkgroup === 6036 ? { talkgroup } : {}), days };
  fs.writeFileSync(path.join(directory, talkgroup === 6036 ? "6036-index.json" : "index.json"), `${JSON.stringify(index, null, 2)}\n`);
  return index;
}

