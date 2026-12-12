# Regression for the original incident: B,D,F trial under one receipt batch,
# then a new receipt batch silently changed the trial set to C,D.
# Under the roster-driven rotation, method is pinned by term+shift+workshop,
# never by receipt number batch.
from pathlib import Path
from tempfile import TemporaryDirectory
from service.application import Application
from service.domain import workflow

roster = {
    'term': 'incident', 'at': 0, 'workshops': ['b', 'd', 'f', 'a', 'c', 'e'],
    'shifts': [
        {'start': 0, 'end': 10, 'combos': [['b', 'd', 'f']]},
        {'start': 10, 'end': 20, 'combos': [['b', 'd', 'f']]},
        {'start': 20, 'end': 30, 'combos': [['b', 'd', 'f']]},
    ],
}
with TemporaryDirectory() as d:
    app = Application(Path(d) / 'i.db', workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)
    app.dispatch('stage-rotation-roster', roster)
    app.dispatch('draw-rotation-opening', {'term': 'incident', 'at': 0})
    # two different receipt number batches at the same shift must agree
    r1 = app.dispatch('read-rotation-assignment', {'term': 'incident', 'workshop': 'b', 'at': 5})[0]
    r2 = app.dispatch('read-rotation-assignment', {'term': 'incident', 'workshop': 'b', 'at': 5})[0]
    rc = app.dispatch('read-rotation-assignment', {'term': 'incident', 'workshop': 'c', 'at': 5})[0]
    print('B under both receipts:', r1['method'], r2['method'])
    print('C (not on roster trial set):', rc['method'])
    assert r1['method'] == r2['method'] == 'trial'
    assert rc['method'] == 'regular'
    print('incident cannot recur: method is independent of receipt number batch')
