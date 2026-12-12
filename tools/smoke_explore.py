import json
from pathlib import Path
from tempfile import TemporaryDirectory

from service.application import Application
from service.domain import strategy, workflow

# term whose first-shift combo always puts workshop 'w' on trial
rotation_input = {
    'term': 't', 'at': 1000, 'workshops': ['w'],
    'shifts': [
        {'start': 100, 'end': 200, 'combos': [['w']]},
        {'start': 200, 'end': 300, 'combos': [['w']]},
        {'start': 300, 'end': 400, 'combos': [[]]},
    ],
}
fixtures = json.loads(Path('fixtures/operator-inputs.json').read_text())
stage_input, request, frames = fixtures['edition'], fixtures['request'], fixtures['observations']

with TemporaryDirectory() as d:
    app = Application(Path(d) / 't.db', workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)
    # holdout disabled -> regular path must have zero exploration term
    no_holdout = {**stage_input, 'holdout_bp': 0, 'name': 'no-holdout'}
    app.dispatch(strategy.ACTIONS['stage'], no_holdout)
    app.dispatch(strategy.ACTIONS['publish'], {'edition': 1, 'epoch': 0, 'at': 80})
    for frame in frames:
        app.dispatch(strategy.ACTIONS['bind'],
                     {'scope': frame['scope'], 'key': frame['key'], 'expected_generation': 0, 'at': 90})
        app.dispatch(strategy.ACTIONS['observe'], frame)
    app.dispatch('stage-rotation-roster', rotation_input)
    app.dispatch('draw-rotation-opening', {'term': 't', 'at': 99})
    regular = app.dispatch(strategy.ACTIONS['decide'],
                           {**request, 'receipt': 'reg', 'at': 110})[0]
    trial = app.dispatch(strategy.ACTIONS['decide'],
                         {**request, 'receipt': 'try', 'at': 110,
                          'trial_term': 't', 'workshop': 'w'})[0]
    print('regular reason =', regular['results'][0]['reason'])
    print('trial   reason =', trial['results'][0]['reason'], trial['selection_method'])
    assert regular['results'][0]['reason'] == 'reclaim_safely'
    assert trial['results'][0]['reason'] == 'explore_clean_bin'
    assert trial['results'][0]['selection_method'] == 'trial'
    # last shift combo is empty -> workshop falls back to regular even within term window
    last = app.dispatch(strategy.ACTIONS['decide'],
                        {**request, 'receipt': 'last', 'at': 350,
                         'trial_term': 't', 'workshop': 'w'})[0]
    print('last shift method =', last['selection_method'], last['rotation_shift'])
    assert last['selection_method'] == 'regular' and last['rotation_shift'] == 2
    print('OK')
