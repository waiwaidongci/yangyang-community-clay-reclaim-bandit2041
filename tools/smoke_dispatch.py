import json
from pathlib import Path
from tempfile import TemporaryDirectory

from service.application import Application
from service.domain import strategy, workflow

rotation_input = {
    'term': 'term-1', 'at': 1000,
    'workshops': ['a', 'b', 'c', 'd', 'e', 'f'],
    'shifts': [
        {'start': 100, 'end': 200, 'combos': [['a', 'b', 'c'], ['a', 'b', 'e'], ['c', 'd', 'f'], ['b', 'e', 'f']]},
        {'start': 200, 'end': 300, 'combos': [['b', 'c', 'e'], ['b', 'c', 'd'], ['a', 'c', 'e'], ['b', 'e', 'f']]},
        {'start': 300, 'end': 400, 'combos': [['a', 'c', 'd'], ['b', 'c', 'e'], ['b', 'd', 'f'], ['b', 'e', 'f']]},
    ],
}
fixtures = json.loads(Path('fixtures/operator-inputs.json').read_text())
stage_input, request, frames = fixtures['edition'], fixtures['request'], fixtures['observations']

with TemporaryDirectory() as d:
    app = Application(Path(d) / 't.db', workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)
    app.dispatch(strategy.ACTIONS['stage'], stage_input)
    app.dispatch(strategy.ACTIONS['publish'], {'edition': 1, 'epoch': 0, 'at': 80})
    for frame in frames:
        app.dispatch(strategy.ACTIONS['bind'],
                     {'scope': frame['scope'], 'key': frame['key'], 'expected_generation': 0, 'at': 90})
        app.dispatch(strategy.ACTIONS['observe'], frame)
    # regular receipt before any rotation
    regular = app.dispatch(strategy.ACTIONS['decide'], {**request, 'receipt': 'r-regular', 'at': 110})[0]
    print('regular method =', regular['selection_method'], regular['rotation_shift'])
    # start a rotation and draw
    app.dispatch('stage-rotation-roster', rotation_input)
    drawn = app.dispatch('draw-rotation-opening', {'term': 'term-1', 'at': 99})[0]
    head = drawn['selected_head_index']
    print('drawn head index =', head, drawn['selected_combos'][0]['workshops'])
    # workshop 'c' on first shift; choose method based on its membership
    first_set = drawn['selected_combos'][0]['workshops']
    expected_c = 'trial' if 'c' in first_set else 'regular'
    rec_c = app.dispatch(strategy.ACTIONS['decide'],
                         {**request, 'receipt': 'r-c-1', 'at': 110,
                          'trial_term': 'term-1', 'workshop': 'c'})[0]
    print('workshop c shift0 method =', rec_c['selection_method'], 'expected', expected_c,
          'shift', rec_c['rotation_shift'], 'term', rec_c['rotation_term'])
    assert rec_c['selection_method'] == expected_c
    # every cart in same workshop+shift uses same method even with a new receipt number
    rec_c2 = app.dispatch(strategy.ACTIONS['decide'],
                          {**request, 'receipt': 'r-c-2', 'at': 150,
                           'trial_term': 'term-1', 'workshop': 'c'})[0]
    assert rec_c2['selection_method'] == rec_c['selection_method'] == expected_c
    print('second receipt same method =', rec_c2['selection_method'])
    # crossing into middle shift at the handover instant (at == 200 -> new shift)
    mid_set = drawn['selected_combos'][1]['workshops']
    expected_mid = 'trial' if 'c' in mid_set else 'regular'
    rec_mid = app.dispatch(strategy.ACTIONS['decide'],
                           {**request, 'receipt': 'r-c-3', 'at': 200,
                            'trial_term': 'term-1', 'workshop': 'c'})[0]
    print('workshop c shift1 method =', rec_mid['selection_method'], 'expected', expected_mid,
          'shift', rec_mid['rotation_shift'])
    assert rec_mid['selection_method'] == expected_mid and rec_mid['rotation_shift'] == 1
    # receipt read-back preserves term/shift/method
    review = app.dispatch('read-decision-receipt', {'receipt': 'r-c-1'})[0]
    print('read-back method/shift/term =', review['receipt']['selection_method'],
          review['receipt']['rotation_shift'], review['receipt']['rotation_term'])
    assert review['receipt']['selection_method'] == expected_c
    print('OK')
