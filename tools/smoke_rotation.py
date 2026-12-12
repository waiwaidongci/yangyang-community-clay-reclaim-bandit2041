import json
from pathlib import Path
from tempfile import TemporaryDirectory

from service.application import Application
from service.domain import workflow

example = {
    'term': 'term-1',
    'at': 1000,
    'workshops': ['a', 'b', 'c', 'd', 'e', 'f'],
    'shifts': [
        {'start': 100, 'end': 200, 'combos': [['a', 'b', 'c'], ['a', 'b', 'e'], ['c', 'd', 'f'], ['b', 'e', 'f']]},
        {'start': 200, 'end': 300, 'combos': [['b', 'c', 'e'], ['b', 'c', 'd'], ['a', 'c', 'e'], ['b', 'e', 'f']]},
        {'start': 300, 'end': 400, 'combos': [['a', 'c', 'd'], ['b', 'c', 'e'], ['b', 'd', 'f'], ['b', 'e', 'f']]},
    ],
}

with TemporaryDirectory() as d:
    app = Application(Path(d) / 't.db', workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)
    stage = app.dispatch('stage-rotation-roster', example)[0]
    m = stage['plan']['metrics']
    print('peak_foremen =', m['peak_foremen'])
    print('avg trips =', m['average_worker_trips'], m['average_worker_trips_value'])
    print('decision =', stage['plan']['decision'])
    print('alternative =', stage['plan']['alternative'])
    # idempotent re-stage
    again = app.dispatch('stage-rotation-roster', example)[0]
    assert again['plan'] == stage['plan']
    # changed roster under same term rejected
    changed = json.loads(json.dumps(example))
    changed['shifts'][0]['combos'][0] = ['a', 'b']
    try:
        app.dispatch('stage-rotation-roster', changed)
        raise AssertionError('expected rotation_changed')
    except Exception as exc:
        print('re-stage conflict code =', getattr(exc, 'code', exc))
    drawn = app.dispatch('draw-rotation-opening', {'term': 'term-1', 'at': 250})[0]
    head = drawn['selected_head_index']
    print('drawn head =', head)
    print('selected combos =', [(c['shift'], c['index'], c['workshops']) for c in drawn['selected_combos']])
    # second draw rejected
    try:
        app.dispatch('draw-rotation-opening', {'term': 'term-1', 'at': 251})
        raise AssertionError('expected already drawn')
    except Exception as exc:
        print('re-draw conflict code =', getattr(exc, 'code', exc))
    # assignment at each shift for each workshop
    for at in (150, 250, 350):
        row = app.dispatch('read-rotation-assignment',
                           {'term': 'term-1', 'workshop': 'c', 'at': at})[0]
        print(f'at={at} workshop=c ->', row['method'], 'shift', row['shift'], 'trial set', row['trial_workshops'])
    # outside window and unknown term -> regular
    out = app.dispatch('read-rotation-assignment',
                       {'term': 'term-1', 'workshop': 'c', 'at': 50})[0]
    print('before window ->', out['method'], out['shift'])
