import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from service.application import Application
from service.domain import strategy, workflow
from service.errors import ServiceError
from tests.test_operator import OperatorSetup


def roster(term='term-1'):
    return {
        'term': term, 'at': 1000,
        'workshops': ['a', 'b', 'c', 'd', 'e', 'f'],
        'shifts': [
            {'start': 100, 'end': 200,
             'combos': [['a', 'b', 'c'], ['a', 'b', 'e'], ['c', 'd', 'f'], ['b', 'e', 'f']]},
            {'start': 200, 'end': 300,
             'combos': [['b', 'c', 'e'], ['b', 'c', 'd'], ['a', 'c', 'e'], ['b', 'e', 'f']]},
            {'start': 300, 'end': 400,
             'combos': [['a', 'c', 'd'], ['b', 'c', 'e'], ['b', 'd', 'f'], ['b', 'e', 'f']]},
        ],
    }


class RotationLifecycleTests(OperatorSetup, unittest.TestCase):
    def setUp(self):
        self.start()
        self.prepare()
        self.feed()

    def test_rotation_survives_restart_and_draw_is_idempotent(self):
        staged = self.invoke('stage-rotation-roster', roster())
        self.assertEqual(staged['plan']['metrics']['peak_foremen'], 2)
        first = self.invoke('draw-rotation-opening', {'term': 'term-1', 'at': 99})
        self.app = Application(self.database, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)
        reread = self.invoke('read-rotation-schedule', {'term': 'term-1'})
        self.assertTrue(reread['drawn'])
        self.assertEqual(reread['selected_head_index'], first['selected_head_index'])
        with self.assertRaises(ServiceError) as raised:
            self.invoke('draw-rotation-opening', {'term': 'term-1', 'at': 100})
        self.assertEqual(raised.exception.code, 'rotation_already_drawn')

    def test_dispatch_receipt_matches_schedule_lookup_for_every_shift(self):
        self.invoke('stage-rotation-roster', roster())
        drawn = self.invoke('draw-rotation-opening', {'term': 'term-1', 'at': 99})
        combos = drawn['selected_combos']
        for shift_index, at in enumerate((110, 210, 310)):
            trial_set = combos[shift_index]['workshops']
            for workshop in ('a', 'b', 'c', 'd', 'e', 'f'):
                receipt = f'r-{shift_index}-{workshop}'
                decision = self.invoke('decide', {**self.request, 'receipt': receipt, 'at': at,
                                                  'trial_term': 'term-1', 'workshop': workshop})
                lookup = self.invoke('read-rotation-assignment',
                                     {'term': 'term-1', 'workshop': workshop, 'at': at})
                expected = 'trial' if workshop in trial_set else 'regular'
                self.assertEqual(decision['selection_method'], expected)
                self.assertEqual(lookup['method'], expected)
                self.assertEqual(decision['rotation_shift'], shift_index)
                review = self.invoke('read-decision-receipt', {'receipt': receipt})['receipt']
                self.assertEqual((review['selection_method'], review['rotation_shift'],
                                  review['rotation_term']),
                                 (expected, shift_index, 'term-1'))

    def test_handover_instant_starts_the_new_shift_half_open(self):
        self.invoke('stage-rotation-roster', roster())
        self.invoke('draw-rotation-opening', {'term': 'term-1', 'at': 99})
        # the last instant of shift 0 still belongs to shift 0 ...
        self.assertEqual(self.invoke('read-rotation-assignment',
                                     {'term': 'term-1', 'workshop': 'c', 'at': 199})['shift'], 0)
        # ... while at == 200 the handover moment already belongs to shift 1
        boundary = self.invoke('read-rotation-assignment',
                               {'term': 'term-1', 'workshop': 'c', 'at': 200})
        self.assertEqual(boundary['shift'], 1)
        # the closing instant 400 is outside every shift window
        closed = self.invoke('read-rotation-assignment',
                             {'term': 'term-1', 'workshop': 'c', 'at': 400})
        self.assertIsNone(closed['shift'])
        self.assertEqual(closed['method'], 'regular')

    def test_unknown_term_and_workshop_are_rejected_or_regular_in_dispatch(self):
        self.invoke('stage-rotation-roster', roster())
        self.invoke('draw-rotation-opening', {'term': 'term-1', 'at': 99})
        with self.assertRaises(ServiceError) as bad_term:
            self.invoke('read-rotation-assignment',
                        {'term': 'nope', 'workshop': 'c', 'at': 150})
        self.assertEqual(bad_term.exception.code, 'unknown_rotation')
        with self.assertRaises(ServiceError) as bad_workshop:
            self.invoke('read-rotation-assignment',
                        {'term': 'term-1', 'workshop': 'z', 'at': 150})
        self.assertEqual(bad_workshop.exception.code, 'unknown_workshop')
        # but the dispatch path degrades safely to regular instead of blocking carts
        decision = self.invoke('decide', {**self.request, 'receipt': 'safe-fallback', 'at': 150,
                                         'trial_term': 'nope', 'workshop': 'c'})
        self.assertEqual(decision['selection_method'], 'regular')
        self.assertIsNone(decision['rotation_shift'])

    def test_repeated_reads_never_change_shift_or_count_a_cart(self):
        self.invoke('stage-rotation-roster', roster())
        self.invoke('draw-rotation-opening', {'term': 'term-1', 'at': 99})
        before = self.invoke('read-rotation-schedule', {'term': 'term-1'})
        for _ in range(5):
            again = self.invoke('read-rotation-assignment',
                                {'term': 'term-1', 'workshop': 'c', 'at': 150})
        after = self.invoke('read-rotation-schedule', {'term': 'term-1'})
        self.assertEqual(before['selected_combos'], after['selected_combos'])
        self.assertEqual(again['method'],
                         'trial' if 'c' in before['selected_combos'][0]['workshops'] else 'regular')
        # read-only assignment lookups must not create dispatch receipts
        rows = self.invoke('sample-outcomes', {'scope': self.request['scope'], 'epoch': 1, 'at': 400})
        self.assertEqual(rows['items'], [])

    def test_infeasible_and_invalid_inputs_map_to_service_statuses(self):
        infeasible = {
            'term': 'bad', 'workshops': ['w1', 'w2'],
            'shifts': [
                {'start': 0, 'end': 1, 'combos': [['w1', 'w2']]},
                {'start': 1, 'end': 2, 'combos': [[]]},
                {'start': 2, 'end': 3, 'combos': [['w1', 'w2']]},
            ],
        }
        with self.assertRaises(ServiceError) as conflict:
            self.invoke('stage-rotation-roster', infeasible)
        self.assertEqual(conflict.exception.status, 409)
        self.assertEqual(conflict.exception.code, 'rotation_infeasible')
        invalid = {'term': 'bad-shape', 'workshops': ['w1'],
                   'shifts': [{'start': 0, 'end': 1, 'combos': [['w1']]}]}
        with self.assertRaises(ServiceError) as bad_input:
            self.invoke('stage-rotation-roster', invalid)
        self.assertEqual(bad_input.exception.status, 422)

    def test_concurrent_lookups_meet_response_budget(self):
        self.invoke('stage-rotation-roster', roster())
        self.invoke('draw-rotation-opening', {'term': 'term-1', 'at': 99})
        instants = (110, 210, 310)

        def lookup(index):
            at = instants[index % 3]
            workshop = 'abcdef'[index % 6]
            start = time.perf_counter()
            result = self.invoke('read-rotation-assignment',
                                 {'term': 'term-1', 'workshop': workshop, 'at': at})
            return time.perf_counter() - start, result['method']

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lookup, range(48)))
        # two foremen x 24 = 48 lookups; at least 46 respond within 90 ms
        within = sum(elapsed <= 0.090 for elapsed, _ in outcomes)
        self.assertGreaterEqual(within, 46)
        self.assertEqual(len(outcomes), 48)

    def test_late_inspection_still_attributes_to_receipt_shift_and_method(self):
        self.invoke('stage-rotation-roster', roster())
        drawn = self.invoke('draw-rotation-opening', {'term': 'term-1', 'at': 99})
        first_set = drawn['selected_combos'][0]['workshops']
        method = 'trial' if 'c' in first_set else 'regular'
        receipt = self.invoke('decide', {**self.request, 'receipt': 'late-cart', 'at': 110,
                                         'trial_term': 'term-1', 'workshop': 'c'})
        self.assertEqual(receipt['selection_method'], method)
        # inspection only arrives after the shift change, yet stays on the original receipt
        feedback = self.invoke('feedback', {'receipt': 'late-cart', 'event': 'late-1',
                                            'at': 112, 'received': 250,
                                            'label': strategy.LABELS[0]})
        self.assertTrue(feedback['recorded'])
        timeline = self.invoke('read-feedback-timeline', {'receipt': 'late-cart'})['timeline']
        self.assertEqual(timeline['item'], receipt['selected'])
        stored = self.invoke('read-decision-receipt', {'receipt': 'late-cart'})['receipt']
        self.assertEqual(stored['rotation_shift'], 0)
        self.assertEqual(stored['selection_method'], method)


if __name__ == '__main__':
    unittest.main()
