#!/usr/bin/env python3
"""Reconcile saved evidence positions and label original archive validation scope."""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BEFORE = "22c191a8686bbb93f5c0a3827c725e3ab09e602e"
CURRENT = "d47482ce01bf48fdffcfe5986cf129ebb26cca4a"
DAYS = ("2026-09-14", "2026-09-18")
PLAN = {
    "evidence-c016c49bc28efae5c94019db": (2, [208,209], 3),
    "evidence-6fd069516d544474a20b5daf": (3, [240,241], 2),
    "evidence-113a0c52a1d1604b8d28edab": (2, [210,211], 2),
    "evidence-29fc7e58e50a74a0e1da2d09": (2, [272,273], 2),
}
def git_read(ref, path):
    return subprocess.check_output(["git", "show", f"{ref}:{path}"], cwd=ROOT).decode()
def path_for(day):
    return f"public/records/openmhz/openmhz-afpd-car-to-car-{day}"
def save(path, value):
    (ROOT/path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
def main():
    maps, current_ids = {}, {}
    for d in DAYS:
        path = path_for(d) + "/calls.json"
        old = json.loads(git_read(BEFORE, path))["calls"]
        new = json.loads(git_read(CURRENT, path))["calls"]
        assert json.loads((ROOT/path).read_text())["calls"] == new
        current_ids[d] = {c["id"]:i for i,c in enumerate(new,1)}
        maps[d] = {i:current_ids[d][c["id"]] for i,c in enumerate(old,1)}
        assert [c["id"] for c in new if c["id"] in {x["id"] for x in old}] == [c["id"] for c in old]
        # Keep the validation results for the original OpenMHz inventory unaltered.
        p = path_for(d)+"/validation.json"
        v = json.loads(git_read(CURRENT,p))
        assert v["count"] == len(old)
        v["supplemental_receiver_backfill"] = {
            "original_openmhz_validated_clip_count": len(old),
            "additional_verified_recordings": len(new)-len(old),
            "current_archive_clip_count": len(new),
            "note": "The original OpenMHz validation above remains historical; the additional verified receiver recordings are registered in calls.json with their own audio checks."
        }
        save(p,v)
        p = path_for(d)+"/README.txt"
        text = git_read(CURRENT,p)
        note = f"Supplemental receiver backfill: the original OpenMHz inventory above remains unchanged as historical validation. {len(new)-len(old)} verified audio recordings were added; calls.json now contains {len(new)} recordings.\n"
        (ROOT/p).write_text(text.rstrip()+"\n"+note)
    # Match the live staging evidence memberships and source metadata by immutable ID.
    p = "data/db-evidenence-associations.json"
    snapshot = json.loads(git_read(CURRENT,p))
    positions, sources = 0,0
    touched = set()
    for radio in snapshot["radio_ids"].values():
        for association in radio["associations"]:
            for group in association["evidence"]:
                d = group["date"]
                if d not in DAYS or group["talkgroup"] != 6001:
                    continue
                for clip in group["clips"]:
                    number = current_ids[d][clip["id"]]
                    if clip["position"] != number:
                        positions += 1
                        clip["position"] = number
                if group["id"] not in PLAN:
                    continue
                revision, numbers, count = PLAN[group["id"]]
                assert group["revision"] == revision and len(group["source_records"]) == count
                for record in group["source_records"]:
                    assert record["clips"] == numbers and record["date"] == d and record["talkgroup"] == 6001
                    record["pre_receiver_import_clips"] = numbers
                    record["clips"] = [maps[d][n] for n in numbers]
                    sources += 1
                group["revision"] += 1
                touched.add(group["id"])
    assert positions == 8 and sources == 9 and touched == PLAN.keys()
    save(p,snapshot)
    # Review labels contain a current-facing numeric reference. Preserve the old
    # report label explicitly while updating the displayed number.
    p = "data/officer-association-evidence.json"
    source = json.loads(git_read(CURRENT,p))
    summary_count = 0
    for record in source["review_leads"]:
        d = record.get("date")
        if d not in DAYS or record.get("talkgroup") != 6001:
            continue
        label = record.get("summary")
        if not isinstance(label,str):
            continue
        new = re.sub(rf"6001:{d}:(\d+)",lambda m:f"6001:{d}:{maps[d][int(m[1])]}",label)
        if new != label:
            record["pre_receiver_import_summary"] = label
            record["summary"] = new
            summary_count += 1
    assert summary_count == 7
    save(p,source)
    print(f"Corrected {positions} saved evidence positions, {sources} source records, {summary_count} review labels; original validation preserved.")
if __name__ == "__main__":
    main()
