import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('consolidate_radio_reviewers', Path(__file__).resolve().parents[1] / 'scripts/consolidate_radio_reviewers.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ConsolidationTests(unittest.TestCase):
    def fixture(self, root):
        path = root / 'public/records/openmhz/day/calls.json'
        path.parent.mkdir(parents=True)
        call = {'id': 'one', 'validated': True, 'reviewer': 'Eric Seamons',
                'validated_by': 'Eric', 'validated_at': 'original-time', 'transcript': 'Keep text',
                'transcript_review': {'reviewer': 'Eric', 'previous_transcript': 'Earlier text',
                                      'edited_at': 'edit-time', 'sha256': 'source-hash'}}
        data = {'calls': [call, {'id': 'two', 'validated': False, 'transcript': 'Unreviewed'}]}
        path.write_text(json.dumps(data, indent=2)+'\n')
        request = {'verified_count': 1, 'verified_ids_sha256': hashlib.sha256(b'one').hexdigest()}
        return path, data, request

    def test_removes_only_duplicate_names_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, expected, request = self.fixture(root)
            result = module.consolidate(root, request)
            expected['calls'][0].pop('validated_by')
            expected['calls'][0]['transcript_review'].pop('reviewer')
            self.assertEqual(json.loads(path.read_text()), expected)
            self.assertEqual(result['removed_field_count'], 2)
            report = (root / 'records-pending-review/radio-reviewer-attribution/consolidation.json').read_bytes()
            self.assertEqual(module.consolidate(root, request)['calls_consolidated'], 0)
            self.assertEqual((root / 'records-pending-review/radio-reviewer-attribution/consolidation.json').read_bytes(), report)

    def test_falls_back_to_old_name_without_changing_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, data, request = self.fixture(root)
            data['calls'][0].pop('reviewer')
            path.write_text(json.dumps(data))
            module.consolidate(root, request)
            result = json.loads(path.read_text())['calls'][0]
            self.assertEqual(result['reviewer'], 'Eric Seamons')
            self.assertTrue(result['validated'])

    def test_conflicts_or_changed_selection_write_nothing(self):
        for conflict in [True, False]:
            with self.subTest(conflict=conflict), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path, data, request = self.fixture(root)
                if conflict:
                    data['calls'][0]['transcript_review']['reviewer'] = 'Another reviewer'
                    path.write_text(json.dumps(data))
                else:
                    request['verified_count'] = 2
                before = path.read_bytes()
                with self.assertRaises(ValueError):
                    module.consolidate(root, request)
                self.assertEqual(path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
