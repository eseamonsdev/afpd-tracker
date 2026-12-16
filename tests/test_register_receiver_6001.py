"""Regression: metadata-only receiver calls must use the standard placeholder."""
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from register_receiver_6001 import merge

class ReceiverRegistrationTests(unittest.TestCase):
    def test_unavailable_receiver_call_keeps_stable_identity_and_placeholder(self):
        day = "2026-09-17"
        filename = "dcfems-6001-1789674473.m4a"
        source = {
            "date": day,
            "talkgroup": 6001,
            "count": 1,
            "calls": [{
                "id": "trunk-recorder:test-id",
                "epoch": 1789674473,
                "original_filename": filename,
                "source_audio_present": False,
                "radio_ids": ["14590039"],
            }],
        }
        archive, stats = merge(source, None, f"openmhz-afpd-car-to-car-{day}")
        call = archive["calls"][0]
        self.assertEqual(call["original_filename"], filename)
        self.assertEqual(call["receiver_source_id"], "trunk-recorder:test-id")
        self.assertEqual(call["id"], "trunk-recorder-test-id")
        self.assertEqual(call["audio_status"], "unavailable")
        self.assertEqual(call["playback_url"], "/records/openmhz/place-holder-audio.m4a")
        self.assertFalse(call["audio_downloaded"])
        self.assertIsNone(call["transcript"])
        self.assertEqual(stats["metadata_only"], 1)

    def test_existing_day_omits_new_unavailable_calls(self):
        day = "2026-09-17"
        original = {"id": "existing-call", "epoch": 1789674470,
                    "original_filename": "dcfems-6001-1789674470.m4a",
                    "audio_status": "unavailable", "audio_downloaded": False,
                    "playback_url": "/records/openmhz/place-holder-audio.m4a"}
        old = {"date": day, "talkgroup": 6001, "count": 1, "calls": [original]}
        source = {"date": day, "talkgroup": 6001, "count": 1, "calls": [{
            "id": "trunk-recorder:new-id", "epoch": 1789674473,
            "original_filename": "dcfems-6001-1789674473.m4a",
            "source_audio_present": False}]}
        archive, stats = merge(source, old, f"openmhz-afpd-car-to-car-{day}")
        self.assertEqual(archive["calls"], [original])
        self.assertEqual(archive["count"], 1)
        self.assertEqual(stats["metadata_only_omitted"], 1)
        self.assertEqual(stats["metadata_only"], 0)

    @patch("register_receiver_6001.stored_audio", return_value=True)
    def test_existing_verified_coverage_survives_recovered_audio(self, mock_storage):
        day = "2026-09-17"
        original = {"id": "existing-call", "epoch": 1789674470,
                    "original_filename": "dcfems-6001-1789674470.m4a"}
        note = "Full-day OpenMHz source inventory verified."
        old = {"date": day, "talkgroup": 6001, "count": 1, "calls": [original],
               "coverage": "complete", "coverage_note": note}
        source = {"date": day, "talkgroup": 6001, "count": 1, "calls": [{
            "id": "trunk-recorder:new-id", "epoch": 1789674473,
            "original_filename": "dcfems-6001-1789674473.m4a",
            "source_audio_present": True}]}
        archive, stats = merge(source, old, f"openmhz-afpd-car-to-car-{day}")
        self.assertEqual(archive["coverage"], "complete")
        self.assertEqual(archive["coverage_note"], note)
        self.assertIn("receiver_coverage_note", archive)
        self.assertEqual(stats["new_verified"], 1)

if __name__ == "__main__":
    unittest.main()
