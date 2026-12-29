import copy
import unittest

from transcribe_radio_batches import filter_radio_targets, selected_indices


class RadioTargetedTranscriptionTests(unittest.TestCase):
    def setUp(self):
        self.data = {'talkgroup': 5922, 'calls': [
            {'radio_ids': ['14590247'], 'epoch': 1},
            {'srcList': [{'src': 9040004}], 'epoch': 2},
            {'srcList': [{'src': 14590044}], 'epoch': 3},
            {'radio_ids': ['14590247'], 'transcript': 'Existing reviewed text', 'epoch': 4},
            {'radio_ids': ['14590044'], 'validated': True, 'epoch': 5},
            {'radio_ids': ['14590044'], 'audio_status': 'unavailable', 'epoch': 6},
        ]}

    def test_selection_preserves_original_indices_and_existing_material(self):
        before = copy.deepcopy(self.data)
        targets = selected_indices(self.data, 'missing')
        result = filter_radio_targets(self.data, targets, '14590247,14590044')
        self.assertEqual(result, [0, 2])
        self.assertEqual(self.data, before)
        self.assertEqual(self.data['calls'][result[1]]['epoch'], 3)

    def test_absent_excerpt_radios_select_no_other_speakers(self):
        self.assertEqual(filter_radio_targets(self.data, [0, 1, 2], '14590084,14590123'), [])

    def test_no_filter_preserves_existing_selection(self):
        self.assertEqual(filter_radio_targets(self.data, [2, 0], ''), [2, 0])

    def test_invalid_ids_are_rejected(self):
        for ids in ('14590247,', '14590247;echo', '0', ' 14590247'):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                filter_radio_targets(self.data, [0], ids)

    def test_other_talkgroup_is_rejected(self):
        self.data['talkgroup'] = 6001
        with self.assertRaises(ValueError):
            filter_radio_targets(self.data, [0], '14590247')
