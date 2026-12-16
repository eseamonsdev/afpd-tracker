"""Reconcile the ten supplemental TG 6001 recordings from saved three-pass ASR."""
import copy
import json
from pathlib import Path
from register_receiver_6001 import write

ROOT = Path(__file__).resolve().parents[1]
# Manually reconciled from actual original, filtered, and context ASR outputs.
# Bracketed portions are uncertain, not verified audio readings.
RECONCILED = {
    "2026-09-14": {
        1789409624: ("Hey, [Hal?], do you want to take that [unclear] contact?", True),
        1789409634: ("[Unclear short reply; possibly 'go for it.']", True),
        1789409657: ("Oh, he's going to be [checked?].", True),
        1789409665: ("Oh, I did not see that. Uh, [somebody else wanted to take it?]", True),
        1789409675: ("[I got you good?] Yeah, I'll take it.", True),
        1789409689: ("Last I spoke to him, he called me a 30-year-old Indiana Jones. I'm not sure what that means, but I don't think it was good.", False),
    },
    "2026-09-18": {
        1789765662: ("Okay, just, you know, it's probably the truck I impounded from the school.", False),
        1789766058: ("No problem, we can find it.", False),
        1789766060: ("8-0-8-8.", False),
        1789767315: ("Hey, where do you want me to take that from?", False),
    },
}

def main():
    for day, decisions in RECONCILED.items():
        path = ROOT / f"public/records/openmhz/openmhz-afpd-car-to-car-{day}/calls.json"
        original = json.loads(path.read_text())
        data = copy.deepcopy(original)
        checkpoints = {}
        for batch in sorted((ROOT / f"transcription-work/6001-receiver/{day}").glob("batch-*.json")):
            for filename, item in json.loads(batch.read_text())["clips"].items():
                if filename in checkpoints:
                    assert checkpoints[filename] == item
                checkpoints[filename] = item
        changed = set()
        for i, call in enumerate(data["calls"], 1):
            epoch = call["epoch"]
            if epoch not in decisions:
                continue
            filename = call["original_filename"]
            assert filename == f"dcfems-6001-{epoch}.m4a"
            ck = checkpoints[filename]
            assert ck["epoch"] == epoch and ck["sha256"] == call["sha256"]
            assert call["sha256"] == call["audio_storage"]["sha256"] and call["audio_storage"]["verified"]
            assert ck["index"] == i
            assert all(ck["passes"][p]["text"].strip() for p in ("original", "filtered", "context"))
            transcript, needs_review = decisions[epoch]
            assert not call.get("validated") and not call.get("transcript") and not call.get("original_transcript"), f"Refusing to replace saved text: {filename}"
            call.update(transcript=transcript, original_transcript=transcript, needs_review=needs_review)
            changed.add(epoch)
        assert changed == set(decisions)
        assert data["enableTranscription"] is True
        assert len(data["calls"]) == len(original["calls"])
        for before, after in zip(original["calls"], data["calls"]):
            assert before == {k:v for k,v in after.items() if k not in ("transcript", "original_transcript", "needs_review")} | {k:v for k,v in before.items() if k in ("transcript","original_transcript","needs_review")}
            if before["epoch"] not in changed:
                assert before == after
        write(path, data)
        print(f"{day}: reconciled {len(changed)} saved three-pass transcripts; all other call fields unchanged.")

if __name__ == "__main__":
    main()
