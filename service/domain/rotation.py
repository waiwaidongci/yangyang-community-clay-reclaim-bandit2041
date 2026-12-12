"""Three-shift rotating selection-method trials.

A station head publishes, per edition/term, the workshops allowed to take the
exploratory selection method, the exact start/end instants of three consecutive
shifts, and the trial combos permitted inside each shift.  A combo lists every
workshop on the trial method during that shift; workshops omitted from a combo
keep using the regular method.

The service fixes the whole rotation table *before* the draw and reports the
two operating costs up front:

* ``peak_foremen``: the busiest handover, i.e. the largest number of workshops
  switching method at one shift boundary, maximised over every equally likely
  opening combo.  Each switching workshop needs one master for the handover.
* ``average_worker_trips``: expected number of paid handover trips per term,
  averaged uniformly over the opening combos, reported as an exact fraction.

Every workshop may switch method at most once across the three shifts, so its
membership sequence over the shifts is monotone.  The service first protects
the minimum peak headcount (safety), then minimises the average pay, following
the tie-breaks stated in :func:`plan_rotation`.
"""
import json
import secrets

from ..codec import encode, payload_hash
from ..errors import ServiceError
from .editions import identifier, identifiers, integer

SHIFTS = 3
MAX_WORKSHOPS = 12
MAX_COMBOS = 8
SHIFT_LABELS = ('first', 'middle', 'last')


def configure(db):
    db.execute('''CREATE TABLE IF NOT EXISTS trial_rotation(
        term TEXT PRIMARY KEY,
        workshops TEXT NOT NULL,
        starts TEXT NOT NULL,
        ends TEXT NOT NULL,
        body TEXT NOT NULL,
        request_hash TEXT NOT NULL,
        planned_at INTEGER NOT NULL,
        drawn INTEGER NOT NULL CHECK(drawn IN (0,1)),
        selected_head INTEGER,
        drawn_at INTEGER
    )''')


def _combo_masks(workshops, combos, label):
    """Validate one shift's combo list and return canonical masks + lists."""
    if not isinstance(combos, list) or not 1 <= len(combos) <= MAX_COMBOS:
        raise ValueError(f'{label} combos must contain 1-{MAX_COMBOS} entries')
    position = {name: index for index, name in enumerate(workshops)}
    masks, canonical = [], []
    for combo in combos:
        if not isinstance(combo, list):
            raise ValueError(f'{label} combo must be a list of workshop identifiers')
        names = [identifier(name, 'workshop') for name in combo]
        if len(names) != len(set(names)):
            raise ValueError(f'{label} combo must not repeat a workshop within a shift')
        unknown = sorted(set(names) - set(workshops))
        if unknown:
            raise ValueError(f'{label} combo lists workshop outside the trial roster: {", ".join(unknown)}')
        mask = 0
        for name in names:
            mask |= 1 << position[name]
        if mask in masks:
            raise ValueError(f'{label} combos must be unique within the shift')
        masks.append(mask)
        canonical.append(sorted(names))
    return masks, canonical


def _switches(left, right):
    return (left ^ right).bit_count()


def _monotone(head, middle, last, workshop_count):
    """A workshop switches method at most once: membership stays monotone."""
    for workshop in range(workshop_count):
        sequence = ((head >> workshop) & 1, (middle >> workshop) & 1,
                    (last >> workshop) & 1)
        if sequence == (1, 0, 1) or sequence == (0, 1, 0):
            return False
    return True


def _choose(head, middle_masks, last_masks, workshop_count, key):
    """Pick the best feasible (middle, last) pair for one opening combo."""
    best = None
    for middle_index, middle in enumerate(middle_masks):
        for last_index, last in enumerate(last_masks):
            if not _monotone(head, middle, last, workshop_count):
                continue
            first_handover = _switches(head, middle)
            second_handover = _switches(middle, last)
            record = (middle_index, last_index, first_handover, second_handover,
                      max(first_handover, second_handover),
                      first_handover + second_handover)
            candidate = key(record)
            if best is None or candidate < best[0]:
                best = (candidate, record)
    return None if best is None else best[1]


def _foreman_key(record):
    middle, last, _h1, _h2, peak, trips = record
    return peak, trips, middle, last


def _trip_key(record):
    middle, last, _h1, _h2, peak, trips = record
    return trips, peak, middle, last


def _fraction(numerator, denominator):
    return {'numerator': numerator, 'denominator': denominator}


def plan_rotation(data):
    """Validate the head's roster and compute the fixed, pre-draw table."""
    term = identifier(data['term'], 'term')
    workshops_in = data.get('workshops')
    if not isinstance(workshops_in, list) or not 1 <= len(workshops_in) <= MAX_WORKSHOPS:
        raise ValueError(f'workshops must contain 1-{MAX_WORKSHOPS} unique identifiers')
    workshops = identifiers(workshops_in, 'workshops')
    shifts_in = data['shifts']
    if not isinstance(shifts_in, list) or len(shifts_in) != SHIFTS:
        raise ValueError('shifts must contain exactly three shift objects')
    shift_doc, masks, starts, ends = [], [], [], []
    previous_end = None
    combo_count = None
    for index, shift in enumerate(shifts_in):
        label = SHIFT_LABELS[index]
        if not isinstance(shift, dict):
            raise ValueError(f'{label} shift must be an object')
        start = integer(shift['start'], f'{label}.start', 0)
        end = integer(shift['end'], f'{label}.end', 0)
        if start >= end:
            raise ValueError(f'{label} shift end must follow its start')
        if previous_end is not None and start != previous_end:
            raise ValueError('shifts must be contiguous: the next start equals the previous end')
        previous_end = end
        shift_masks, canonical = _combo_masks(workshops, shift['combos'], label)
        if combo_count is None:
            combo_count = len(shift_masks)
        elif len(shift_masks) != combo_count:
            raise ValueError('each shift must offer the same number of combos')
        starts.append(start)
        ends.append(end)
        masks.append(shift_masks)
        shift_doc.append({'shift': index, 'label': label, 'start': start, 'end': end,
                          'combos': [{'index': i, 'workshops': names}
                                     for i, names in enumerate(canonical)]})
    head_masks, middle_masks, last_masks = masks

    def resolve(selector):
        openings = []
        for head_index, head in enumerate(head_masks):
            chosen = _choose(head, middle_masks, last_masks, len(workshops), selector)
            if chosen is None:
                return None
            middle_index, last_index, first_handover, second_handover, peak, trips = chosen
            openings.append({'head_index': head_index,
                             'head_workshops': shift_doc[0]['combos'][head_index]['workshops'],
                             'middle_index': middle_index,
                             'middle_workshops': shift_doc[1]['combos'][middle_index]['workshops'],
                             'last_index': last_index,
                             'last_workshops': shift_doc[2]['combos'][last_index]['workshops'],
                             'first_handover': first_handover,
                             'second_handover': second_handover,
                             'peak_foremen': peak,
                             'worker_trips': trips})
        return openings

    foreman_openings = resolve(_foreman_key)
    if foreman_openings is None:
        raise ServiceError(409, 'rotation_infeasible',
                           'No rotation keeps every workshop on one method change at most; do not open the trial')
    trip_openings = resolve(_trip_key)

    head_count = len(head_masks)
    peak = max(row['peak_foremen'] for row in foreman_openings)
    total_trips = sum(row['worker_trips'] for row in foreman_openings)
    trip_first_peak = max(row['peak_foremen'] for row in trip_openings)
    trip_first_total = sum(row['worker_trips'] for row in trip_openings)

    return {
        'term': term,
        'workshops': workshops,
        'shifts': shift_doc,
        'combo_count': combo_count,
        'openings': foreman_openings,
        'metrics': {
            'peak_foremen': peak,
            'average_worker_trips': _fraction(total_trips, head_count),
            'average_worker_trips_value': total_trips / head_count,
            'external_heads_by_opening': [
                max(0, row['peak_foremen'] - peak) for row in foreman_openings],
        },
        'alternative': {
            'protected': 'worker_trips',
            'peak_foremen': trip_first_peak,
            'average_worker_trips': _fraction(trip_first_total, head_count),
            'average_worker_trips_value': trip_first_total / head_count,
            'extra_foremen': trip_first_peak - peak,
            'extra_worker_trips': _fraction(total_trips - trip_first_total, head_count),
        },
        'decision': {
            'protected_minimum': 'peak_foremen',
            'extra_foremen': 0,
            'extra_worker_trips': _fraction(total_trips - trip_first_total, head_count),
        },
    }


def stage(db, data):
    plan = plan_rotation(data)
    term = plan['term']
    planned_at = integer(data.get('at', 0), 'at', 0)
    fingerprint = payload_hash(data)
    workshops_json = json.dumps(plan['workshops'], ensure_ascii=False)
    starts_json = json.dumps([shift['start'] for shift in plan['shifts']])
    ends_json = json.dumps([shift['end'] for shift in plan['shifts']])
    body = encode(plan)
    existing = db.execute('SELECT * FROM trial_rotation WHERE term=?', (term,)).fetchone()
    if existing is not None:
        if existing['request_hash'] != fingerprint:
            raise ServiceError(409, 'rotation_changed',
                               'A fixed rotation already exists for this term; use a new term name')
        return _document(term, existing['workshops'], existing['starts'], existing['ends'],
                         existing['body'], 1, existing['selected_head'], existing['drawn_at'])
    db.execute('''INSERT INTO trial_rotation(term,workshops,starts,ends,body,request_hash,planned_at,drawn)
        VALUES(?,?,?,?,?,?,?,0)''',
               (term, workshops_json, starts_json, ends_json, body, fingerprint, planned_at))
    return _document(term, workshops_json, starts_json, ends_json, body, 0, None, None)


def uniform_head(combo_count, rng=secrets):
    """Every opening combo has the same chance, including zero-cart workshops."""
    return rng.randbelow(combo_count)


def draw(db, data):
    term = identifier(data['term'], 'term')
    at = integer(data.get('at', 0), 'at', 0)
    row = db.execute('SELECT * FROM trial_rotation WHERE term=?', (term,)).fetchone()
    if row is None:
        raise ServiceError(404, 'unknown_rotation', 'Stage the rotation before drawing an opening combo')
    if row['drawn']:
        raise ServiceError(409, 'rotation_already_drawn', 'The opening combo for this term is fixed')
    plan = json.loads(row['body'])
    selected = uniform_head(plan['combo_count'])
    db.execute('UPDATE trial_rotation SET drawn=1, selected_head=?, drawn_at=? WHERE term=?',
               (selected, at, term))
    return _document(row['term'], row['workshops'], row['starts'], row['ends'], row['body'],
                     1, selected, at)


def _document(term, workshops_json, starts_json, ends_json, body, drawn, selected_head, drawn_at):
    plan = json.loads(body)
    document = {'term': term, 'workshops': json.loads(workshops_json),
                'starts': json.loads(starts_json), 'ends': json.loads(ends_json),
                'drawn': bool(drawn), 'plan': plan}
    if drawn and selected_head is not None:
        opening = plan['openings'][selected_head]
        document['selected_head_index'] = selected_head
        document['drawn_at'] = drawn_at
        document['selected_combos'] = [
            {'shift': 0, 'index': selected_head,
             'workshops': plan['shifts'][0]['combos'][selected_head]['workshops']},
            {'shift': 1, 'index': opening['middle_index'],
             'workshops': plan['shifts'][1]['combos'][opening['middle_index']]['workshops']},
            {'shift': 2, 'index': opening['last_index'],
             'workshops': plan['shifts'][2]['combos'][opening['last_index']]['workshops']},
        ]
    return document


def read_schedule(db, data):
    term = identifier(data['term'], 'term')
    row = db.execute('SELECT * FROM trial_rotation WHERE term=?', (term,)).fetchone()
    if row is None:
        raise ServiceError(404, 'unknown_rotation', 'No rotation is staged for this term')
    return _document(row['term'], row['workshops'], row['starts'], row['ends'], row['body'],
                     row['drawn'], row['selected_head'], row['drawn_at'])


def method_for(db, term, workshop, at):
    """Resolve the selection method for a dispatch request; never raises.

    Returns ``(method, shift_index, trial_workshops)``.  Unknown terms,
    undrawn rotations and instants outside the three shifts fall back to the
    regular method so the ordinary reclaim path is never blocked.
    """
    if not isinstance(term, str) or not isinstance(workshop, str):
        return 'regular', None, []
    row = db.execute('SELECT * FROM trial_rotation WHERE term=?', (term,)).fetchone()
    if row is None or not row['drawn']:
        return 'regular', None, []
    workshops = json.loads(row['workshops'])
    if workshop not in workshops:
        return 'regular', None, []
    starts, ends = json.loads(row['starts']), json.loads(row['ends'])
    shift_index = next((i for i in range(SHIFTS) if starts[i] <= at < ends[i]), None)
    if shift_index is None:
        return 'regular', None, []
    plan = json.loads(row['body'])
    opening = plan['openings'][row['selected_head']]
    combo_index = (row['selected_head'], opening['middle_index'],
                   opening['last_index'])[shift_index]
    combo_workshops = plan['shifts'][shift_index]['combos'][combo_index]['workshops']
    method = 'trial' if workshop in combo_workshops else 'regular'
    return method, shift_index, combo_workshops


def read_assignment(db, data):
    """Resolve the method a workshop must use at an instant, and read it back."""
    term = identifier(data['term'], 'term')
    workshop = identifier(data['workshop'], 'workshop')
    at = integer(data['at'], 'at', 0)
    row = db.execute('SELECT * FROM trial_rotation WHERE term=?', (term,)).fetchone()
    if row is None:
        raise ServiceError(404, 'unknown_rotation', 'No rotation is staged for this term')
    workshops = json.loads(row['workshops'])
    if workshop not in workshops:
        raise ServiceError(404, 'unknown_workshop', 'The workshop is not on this term roster')
    starts, ends = json.loads(row['starts']), json.loads(row['ends'])
    shift_index = next((i for i in range(SHIFTS) if starts[i] <= at < ends[i]), None)
    if not row['drawn'] or shift_index is None:
        return {'term': term, 'workshop': workshop, 'at': at, 'shift': shift_index,
                'method': 'regular', 'trial_workshops': [], 'drawn': bool(row['drawn'])}
    plan = json.loads(row['body'])
    opening = plan['openings'][row['selected_head']]
    combo_index = (row['selected_head'], opening['middle_index'],
                   opening['last_index'])[shift_index]
    combo_workshops = plan['shifts'][shift_index]['combos'][combo_index]['workshops']
    return {'term': term, 'workshop': workshop, 'at': at, 'shift': shift_index,
            'method': 'trial' if workshop in combo_workshops else 'regular',
            'trial_workshops': combo_workshops, 'drawn': True}
