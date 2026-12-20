import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'db/calls_from_db.py'
spec = importlib.util.spec_from_file_location('calls_from_db', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ReconcileTests(unittest.TestCase):
    def test_reviewer_round_trip_preserves_review_history_and_transcript(self):
        with tempfile.TemporaryDirectory(dir=module.ROOT) as directory:
            archives = Path(directory)
            path = archives / 'calls.json'
            history = {'validated_at': 'review-time', 'transcript_review': {'previous_transcript': 'Earlier text'}}
            call = {'id': 'one', 'transcript': 'Same text', 'validated': True, **history}
            path.write_text(json.dumps({'calls': [call]}))
            with sqlite3.connect(':memory:') as connection:
                connection.execute('CREATE TABLE radio_clips (id TEXT, archive_path TEXT, transcript TEXT, transcript_validated INTEGER)')
                connection.executescript((module.ROOT / 'db/migrations/0008_radio_reviewers.sql').read_text())
                connection.execute('INSERT INTO radio_clips VALUES (?, ?, ?, ?, ?)',
                                   ('one', path.relative_to(module.ROOT).as_posix(), 'Same text', 1, 'Eric Seamons'))
                module.reconcile(connection, archives)
                after = json.loads(path.read_text())['calls'][0]
                self.assertEqual(after, {**call, 'reviewer': 'Eric Seamons'})
                connection.execute('UPDATE radio_clips SET reviewer=NULL')
                module.reconcile(connection, archives)
                self.assertEqual(json.loads(path.read_text())['calls'][0], after)

    def test_blank_database_transcripts_never_erase_completed_json_text(self):
        for blank in [None, '', '   ', '\n\t']:
            with self.subTest(blank=blank), tempfile.TemporaryDirectory(dir=module.ROOT) as directory:
                archives = Path(directory)
                path = archives / 'calls.json'
                data = {'calls': [{'id': 'one', 'transcript': 'Completed transcription', 'validated': True}]}
                path.write_text(json.dumps(data))
                with sqlite3.connect(':memory:') as connection:
                    connection.execute('CREATE TABLE radio_clips (id TEXT, archive_path TEXT, transcript TEXT, transcript_validated INTEGER)')
                    connection.execute('INSERT INTO radio_clips VALUES (?, ?, ?, ?)', ('one', path.relative_to(module.ROOT).as_posix(), blank, 0))
                    module.reconcile(connection, archives)
                self.assertEqual(json.loads(path.read_text()), data)

    def test_updates_only_transcript_fields_and_rejects_missing_clip_before_writing(self):
        with tempfile.TemporaryDirectory(dir=module.ROOT) as directory:
            archives = Path(directory)
            path = archives / 'calls.json'
            content = {'calls': [{'id': 'one', 'note': 'keep', 'transcript': 'old', 'validated': False}]}
            path.write_text(json.dumps(content), encoding='utf-8')
            relative = path.relative_to(module.ROOT).as_posix()
            with sqlite3.connect(':memory:') as connection:
                connection.execute('CREATE TABLE radio_clips (id TEXT, archive_path TEXT, transcript TEXT, transcript_validated INTEGER)')
                connection.execute('INSERT INTO radio_clips VALUES (?, ?, ?, ?)', ('one', relative, 'new', 1))
                module.reconcile(connection, archives)
                self.assertEqual(json.loads(path.read_text()), {'calls': [
                    {'id': 'one', 'note': 'keep', 'transcript': 'new', 'validated': True}]})
                connection.execute('INSERT INTO radio_clips VALUES (?, ?, ?, ?)', ('missing', relative, 'text', 0))
                with self.assertRaises(ValueError):
                    module.reconcile(connection, archives)


if __name__ == '__main__':
    unittest.main()
