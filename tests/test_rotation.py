import unittest
from collections import Counter
from fractions import Fraction

from service.domain import rotation
from service.errors import ServiceError


def example_roster():
    return {
        'term': 'term-1', 'at': 1000,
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


class PlanningTests(unittest.TestCase):
    def test_spec_example_metrics_match_brute_force(self):
        plan = rotation.plan_rotation(example_roster())
        metrics = plan['metrics']
        self.assertEqual(metrics['peak_foremen'], 2)
        self.assertEqual(metrics['average_worker_trips'], {'numerator': 8, 'denominator': 4})
        self.assertEqual(Fraction(8, 4), Fraction(2, 1))
        # head combo index 2 (CDF) is the costly opening: four paid trips
        openings = {row['head_index']: row for row in plan['openings']}
        self.assertEqual(openings[2]['worker_trips'], 4)
        self.assertEqual(openings[2]['peak_foremen'], 2)
        # every workshop changes method at most once on every opening
        for row in plan['openings']:
            for workshop in range(6):
                membership = tuple(
                    (combo >> workshop) & 1 for combo in (
                        rotation_masks(row, plan)))
                self.assertNotIn(membership, ((1, 0, 1), (0, 1, 0)))

    def test_each_opening_previews_next_two_shifts(self):
        plan = rotation.plan_rotation(example_roster())
        for row in plan['openings']:
            self.assertEqual(len(row['head_workshops']),
                             len(set(row['head_workshops'])))
            self.assertIn(row['middle_index'], range(4))
            self.assertIn(row['last_index'], range(4))
            self.assertEqual(row['first_handover'] + row['second_handover'],
                             row['worker_trips'])
            self.assertEqual(max(row['first_handover'], row['second_handover']),
                             row['peak_foremen'])

    def test_service_protects_foreman_minimum_first(self):
        plan = rotation.plan_rotation(example_roster())
        self.assertEqual(plan['decision']['protected_minimum'], 'peak_foremen')
        self.assertEqual(plan['decision']['extra_foremen'], 0)

    def test_infeasible_roster_is_refused(self):
        # middle forces every workshop to flip, last mirrors the head: any path
        # makes each workshop change twice.
        roster = {
            'term': 'bad', 'workshops': ['w1', 'w2'],
            'shifts': [
                {'start': 1, 'end': 2, 'combos': [['w1', 'w2']]},
                {'start': 2, 'end': 3, 'combos': [[]]},
                {'start': 3, 'end': 4, 'combos': [['w1', 'w2']]},
            ],
        }
        with self.assertRaises(ServiceError) as raised:
            rotation.plan_rotation(roster)
        self.assertEqual(raised.exception.code, 'rotation_infeasible')

    def test_validation_rejects_bad_shapes(self):
        def unequal_counts(r):
            r['shifts'][0]['combos'].append(['a'])

        def nine_combos(r):
            for shift in r['shifts']:
                shift['combos'] = [[name] for name in 'abcdefghi']

        def non_contiguous(r):
            r['shifts'][1]['start'] = 250

        def repeated_workshop(r):
            r['shifts'][0]['combos'][0].append('a')

        def workshop_off_roster(r):
            r['shifts'][0]['combos'][0].append('z')

        def duplicate_combo(r):
            r['shifts'][0]['combos'][1] = list(r['shifts'][0]['combos'][0])

        for mutate in (unequal_counts, nine_combos, non_contiguous,
                       repeated_workshop, workshop_off_roster, duplicate_combo):
            roster = example_roster()
            mutate(roster)
            with self.subTest(mutate.__name__):
                with self.assertRaises((ValueError, ServiceError)):
                    rotation.plan_rotation(roster)

    def test_limits_twelve_workshops_and_eight_combos(self):
        workshops = [f'w{i}' for i in range(12)]
        roster = {
            'term': 'max', 'workshops': workshops,
            'shifts': [
                {'start': 1, 'end': 2, 'combos': [workshops[:k] for k in range(8)]},
                {'start': 2, 'end': 3, 'combos': [workshops[:k] for k in range(8)]},
                {'start': 3, 'end': 4, 'combos': [workshops[:k] for k in range(8)]},
            ],
        }
        plan = rotation.plan_rotation(roster)
        self.assertEqual(plan['combo_count'], 8)
        self.assertEqual(len(plan['workshops']), 12)
        too_many = {**roster, 'workshops': workshops + ['w12']}
        with self.assertRaises(ValueError):
            rotation.plan_rotation(too_many)


def rotation_masks(row, plan):
    def mask_of(shift_index, combo_index):
        names = plan['shifts'][shift_index]['combos'][combo_index]['workshops']
        return sum(1 << plan['workshops'].index(name) for name in names)
    return (mask_of(0, row['head_index']),
            mask_of(1, row['middle_index']),
            mask_of(2, row['last_index']))


class FairnessTests(unittest.TestCase):
    def test_uniform_head_uses_cryptographic_range(self):
        counts = Counter(rotation.uniform_head(4) for _ in range(4000))
        self.assertEqual(set(counts), {0, 1, 2, 3})
        # each combo within a loose statistical band (true uniform expectation 1000)
        self.assertTrue(all(700 <= count <= 1300 for count in counts.values()))

    def test_uniformity_does_not_depend_on_workshop_cart_volume(self):
        # the draw has no access to cart counts: signature is only the combo count
        import inspect
        parameters = inspect.signature(rotation.uniform_head).parameters
        self.assertEqual(list(parameters), ['combo_count', 'rng'])
        self.assertEqual(Counter(rotation.uniform_head(1) for _ in range(50)), Counter({0: 50}))

    def test_empty_combo_means_everyone_uses_regular_method(self):
        roster = {
            'term': 'empty', 'workshops': ['w1', 'w2'],
            'shifts': [
                {'start': 1, 'end': 2, 'combos': [[], ['w1']]},
                {'start': 2, 'end': 3, 'combos': [[], ['w1']]},
                {'start': 3, 'end': 4, 'combos': [[], ['w1']]},
            ],
        }
        plan = rotation.plan_rotation(roster)
        zero_opening = next(row for row in plan['openings'] if row['head_index'] == 0)
        self.assertEqual(zero_opening['worker_trips'], 0)
        self.assertEqual(zero_opening['peak_foremen'], 0)

    def test_shifts_may_start_at_zero_and_planning_is_deterministic(self):
        roster = {
            'term': 'zero', 'workshops': ['w1', 'w2'],
            'shifts': [
                {'start': 0, 'end': 5, 'combos': [['w1'], ['w2']]},
                {'start': 5, 'end': 10, 'combos': [['w1'], ['w2']]},
                {'start': 10, 'end': 15, 'combos': [['w1'], ['w2']]},
            ],
        }
        first = rotation.plan_rotation(roster)
        second = rotation.plan_rotation({**roster, 'term': 'zero-copy'})
        self.assertEqual(first['openings'], second['openings'])
        self.assertEqual(first['metrics'], second['metrics'])

    def test_draw_is_uniform_over_head_combos(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from service.application import Application

        with TemporaryDirectory() as directory:
            app = Application(Path(directory) / 'f.db', rotation.configure,
                              {'stage-rotation-roster': rotation.stage,
                               'draw-rotation-opening': rotation.draw},
                              replay_actions=set())
            terms = [f'term-{i}' for i in range(1200)]
            for term in terms:
                roster = example_roster()
                roster['term'] = term
                app.dispatch('stage-rotation-roster', roster)
            drawn = Counter(
                app.dispatch('draw-rotation-opening', {'term': term, 'at': 5})[0]['selected_head_index']
                for term in terms)
            self.assertEqual(set(drawn), {0, 1, 2, 3})
            self.assertTrue(all(200 <= count <= 400 for count in drawn.values()), drawn)


if __name__ == '__main__':
    unittest.main()
