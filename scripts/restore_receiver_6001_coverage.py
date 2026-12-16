#!/usr/bin/env python3
"""Restore original OpenMHz inventory verification, not a claim of RF reception."""
import json
import subprocess
from pathlib import Path
from register_receiver_6001 import write

ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = "22c191a8686bbb93f5c0a3827c725e3ab09e602e"
BEFORE = "76c9277a9c5f619db130b095a2d345af6d183b08"
RECEIVER_NOTE = ("Supplemental Trunk Recorder metadata does not independently establish complete "
                 "reception. Prior OpenMHz inventory coverage remains unchanged.")
def committed(ref, path):
    return json.loads(subprocess.check_output(["git", "show", f"{ref}:{path}"], cwd=ROOT))
def main():
    restored = 0
    for day in range(9, 31):
        path = f"public/records/openmhz/openmhz-afpd-car-to-car-2026-09-{day:02}/calls.json"
        original = committed(ORIGINAL, path)
        before = committed(BEFORE, path)
        assert original["coverage"] == "complete"
        assert original["collected_through_utc"] == before["collected_through_utc"]
        current = json.loads((ROOT / path).read_text())
        desired = {**before, "coverage": original["coverage"],
                   "coverage_note": original["coverage_note"],
                   "receiver_coverage_note": RECEIVER_NOTE}
        assert current == before or current == desired, f"Unexpected concurrent edit in {path}"
        assert desired["calls"] == before["calls"] and desired["count"] == before["count"]
        if before["coverage"] != "complete":
            restored += 1
        write(ROOT / path, desired)
    assert restored == 15
    print("Restored 15 coverage statuses and 22 original OpenMHz verification notes.")
if __name__ == "__main__":
    main()
