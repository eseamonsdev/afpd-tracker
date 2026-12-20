import importlib.util
import pathlib
import unittest


path = pathlib.Path(__file__).resolve().parents[1] / 'scripts/reconcile_utah_county_snapshot.py'
spec = importlib.util.spec_from_file_location('county_reconcile', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def passes(a, b, c):
    return {k: {'text': t, 'segments': []} for k, t in zip(module.KINDS, (a, b, c))}


class ReconcileTests(unittest.TestCase):
    def test_agreement_does_not_imply_audio_verification(self):
        text, method = module.conservative_text(passes('Copy.', 'copy', 'Copy.'))
        self.assertEqual(text, 'Copy.')
        self.assertEqual(method, 'three-pass-agreement')

    def test_no_silent_majority_vote_on_numeric_disagreement(self):
        text, method = module.conservative_text(passes('42.', '43.', '42.'))
        self.assertIn('Unclear', text)
        self.assertIn('42', text)
        self.assertIn('43', text)

    def test_missing_original_does_not_promote_context_to_verified_speech(self):
        text, method = module.conservative_text(passes('', '', 'Previously dispatched words.'))
        self.assertIn('Unclear', text)
        self.assertEqual(method, 'original-empty')

    def test_long_text_keeps_shared_words_and_marks_insertions(self):
        a = 'The vehicle is at the house on Main Street and is not blocking traffic.'
        b = 'The vehicle is at the house on Main Street and is blocking traffic.'
        text, method = module.conservative_text(passes(a, b, a))
        self.assertIn('[not?]', text)
        self.assertIn('Main Street', text)
        self.assertEqual(method, 'bracketed-pass-disagreements')

    def test_empty_passes_and_repetition_are_not_clean_speech(self):
        self.assertIn('Unclear', module.conservative_text(passes('', '', ''))[0])
        r = {'passes': passes('A'*40, 'A'*40, 'A'*40)}
        self.assertTrue(module.concerns(r))


if __name__ == '__main__':
    unittest.main()
