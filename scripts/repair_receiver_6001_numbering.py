#!/usr/bin/env python3
"""One-time staging repair. Preserve all original stable IDs and all verified audio."""
import json
import subprocess
from pathlib import Path
from register_receiver_6001 import write

ROOT = Path(__file__).resolve().parents[1]
BASE = "1ba2116ddc9e80997630370427db068c251cab8a"
BEFORE = "b37d5461^"
REPORT = Path("records-pending-review/receiver-6001-registration-summary.json")
DAYS = ("2026-09-14", "2026-09-18")
def read(path):
    return json.loads((ROOT / path).read_text())
def previous(ref, path):
    return json.loads(subprocess.check_output(["git", "show", f"{ref}:{path.as_posix()}"], cwd=ROOT))
def save(path, value):
    (ROOT / path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
def manifest(day):
    return Path(f"public/records/openmhz/openmhz-afpd-car-to-car-{day}/calls.json")

def main():
    initial = previous(BASE, REPORT)
    report = read(REPORT)
    assert initial["totals"]["metadata_only"] == 405
    excluded = 0
    for day, stats in initial["days"].items():
        n = stats.get("metadata_only", 0)
        if not n or not stats.get("old"):
            continue
        path = manifest(day)
        source = previous(BASE, path)
        old = previous(BEFORE, path)
        stable = {c["id"] for c in old["calls"]}
        remove = [c for c in source["calls"] if c["id"] not in stable and
                  c.get("audio_status") == "unavailable" and not c.get("audio_downloaded")
                  and c.get("receiver_source_id")]
        assert len(remove) == n
        raw = read(Path(f"records-pending-review/openmhz-metadata/car-to-car/{day}/calls.json"))
        recovered = {c["id"] for c in raw["calls"]}
        assert all(c["receiver_source_id"] in recovered and not c.get("transcript") and
                   not c.get("validated") for c in remove)
        remove_ids = {c["id"] for c in remove}
        desired = {**source, "calls": [c for c in source["calls"] if c["id"] not in remove_ids]}
        desired["count"] = len(desired["calls"])
        assert [c["id"] for c in desired["calls"] if c["id"] in stable] == [c["id"] for c in old["calls"]]
        assert desired["count"] == stats["old"] + stats.get("new_verified", 0)
        current = read(path)
        assert current == source or current == desired, f"Unexpected concurrent change: {path}"
        write(ROOT / path, desired)
        report["days"][day].pop("metadata_only", None)
        report["days"][day]["metadata_only_omitted"] = n
        excluded += n
    assert excluded == 405
    report["totals"].pop("metadata_only", None)
    report["totals"]["metadata_only_omitted"] = excluded
    save(REPORT, report)

    mappings, old_files, stable_maps, summary = {}, {}, {}, {}
    for day in DAYS:
        old = previous(BEFORE, manifest(day))["calls"]
        now = read(manifest(day))["calls"]
        by_id = {c["id"]: i for i, c in enumerate(now, 1)}
        assert len(by_id) == len(now)
        mappings[day] = {i: by_id[c["id"]] for i, c in enumerate(old, 1)}
        old_files[day] = {i: c["original_filename"] for i, c in enumerate(old, 1)}
        stable_maps[day] = {i: c["id"] for i, c in enumerate(old, 1)}
        assert [c["id"] for c in now if c["id"] in set(stable_maps[day].values())] == list(stable_maps[day].values())
        summary[day] = [{"id": stable_maps[day][i], "filename": old_files[day][i],
                         "old_number": i, "new_number": n} for i, n in mappings[day].items() if i != n]

    def remap(value, inherited_day=None, inherited_tg=None):
        if isinstance(value, list):
            for item in value:
                remap(item, inherited_day, inherited_tg)
        elif isinstance(value, dict):
            day = value.get("date", inherited_day)
            tg = value.get("talkgroup", inherited_tg)
            if day in mappings and tg == 6001:
                table = mappings[day]
                for key in ("clips", "cue_clips"):
                    if isinstance(value.get(key), list) and all(isinstance(n, int) for n in value[key]):
                        value[key] = [table[n] for n in value[key]]
                for key in ("number", "clip_number"):
                    n = value.get(key)
                    if isinstance(n, int):
                        if "filename" in value:
                            assert value["filename"] == old_files[day][n]
                        if "call_id" in value:
                            assert value["call_id"] == stable_maps[day][n]
                        value[key] = table[n]
            for item in value.values():
                if isinstance(item, (dict, list)):
                    remap(item, day, tg)

    paths = [Path("data/officer-association-evidence.json"), *[
        Path("data/voice-profiles") / (name + ".json") for name in
        ("steven-g-hawkins", "bryce-tholl", "ronald-j-bibeau", "greg-b-mecham")]]
    for path in paths:
        original = previous(BASE, path)
        current = read(path)
        desired = previous(BASE, path)
        remap(desired)
        assert current == original or current == desired, f"Unexpected concurrent change: {path}"
        if current != desired:
            save(path, desired)
    # The original exported DB snapshot and historical source notes are preserved.
    # This mapping can be used for a separate, ID-keyed staging D1 reconciliation.
    save(Path("records-pending-review/receiver-6001-clip-number-mapping.json"),
         {"old_reference": BEFORE, "excluded_unavailable": excluded, "days": summary})
    print("Verified stable IDs and remapped active reference numbers:",
          {d: len(v) for d, v in summary.items()})
if __name__ == "__main__":
    main()
