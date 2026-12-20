import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/assign_radio_reviewer.py'
spec = importlib.util.spec_from_file_location('assign_radio_reviewer', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ReviewerAssignmentTests(unittest.TestCase):
    def fixture(self, root):
        path = root / 'public/records/openmhz/day/calls.json'
        path.parent.mkdir(parents=True)
        data = {'talkgroup': 6001, 'date': '2026-11-01', 'calls': [
            {'id': 'verified', 'validated': True, 'transcript': 'Keep this text',
             'validated_by': 'Eric', 'transcript_review': {'reviewer': 'Original reviewer'}},
            {'id': 'unverified', 'validated': False, 'transcript': 'Also unchanged'}]}
        path.write_text(json.dumps(data, indent=2)+'\n')
        request = {'reviewer': 'Eric Seamons', 'verified_count': 1,
                   'verified_ids_sha256': hashlib.sha256(b'verified').hexdigest()}
        return path, data, request

    def test_assigns_only_verified_calls_and_preserves_alternate_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, before, request = self.fixture(root)
            result = module.assign(root, request)
            after = json.loads(path.read_text())
            self.assertEqual(after['calls'][0].pop('reviewer'), 'Eric Seamons')
            self.assertEqual(after, before)
            report = json.loads((root / 'records-pending-review/radio-reviewer-attribution/alternate-fields.json').read_text())
            self.assertEqual({f['field'] for f in report['calls'][0]['alternate_fields']},
                             {'validated_by', 'transcript_review.reviewer'})
            self.assertEqual(result['updated'], 1)
            self.assertEqual(module.assign(root, request)['updated'], 0)

    def test_changed_selection_stops_before_any_archive_is_written(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, before, request = self.fixture(root)
            request['verified_count'] = 2
            with self.assertRaisesRegex(ValueError, 'selection changed'):
                module.assign(root, request)
            self.assertEqual(json.loads(path.read_text()), before)


if __name__ == '__main__':
    unittest.main()
