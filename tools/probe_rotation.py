"""Brute-force verification of the rotation example stated in the spec."""
from fractions import Fraction


def mask(s):
    return sum(1 << (ord(ch) - ord('A')) for ch in s)


head = [mask(s) for s in ('ABC', 'ABE', 'CDF', 'BEF')]
mid = [mask(s) for s in ('BCE', 'BCD', 'ACE', 'BEF')]
last = [mask(s) for s in ('ACD', 'BCE', 'BDF', 'BEF')]


def switches(a, b):
    return (a ^ b).bit_count()


def valid_path(h, m, l):
    # each workshop changes method at most once over the three shifts
    return all(not (((h >> w) & 1) != ((m >> w) & 1) and
                   ((m >> w) & 1) != ((l >> w) & 1)) for w in range(6))


per_head = []
for hi, h in enumerate(head):
    paths = []
    for mi, m in enumerate(mid):
        for li, l in enumerate(last):
            if not valid_path(h, m, l):
                continue
            k1, k2 = switches(h, m), switches(m, l)
            paths.append({'mid': mi, 'last': li, 'h1': k1, 'h2': k2,
                          'peak': max(k1, k2), 'trips': k1 + k2})
    best_foreman = min(paths, key=lambda p: (p['peak'], p['trips'], p['mid'], p['last']))
    best_trips = min(paths, key=lambda p: (p['trips'], p['peak'], p['mid'], p['last']))
    per_head.append((hi, paths, best_foreman, best_trips))
    print(f'head {hi}: {len(paths)} valid paths')
    for p in paths:
        print('   ', p)
    print('  best protecting foreman peak:', best_foreman)
    print('  best protecting trips:       ', best_trips)

K_star = max(b[2]['peak'] for b in per_head)
T_star = Fraction(sum(b[2]['trips'] for b in per_head), len(head))
K_trip = max(b[3]['peak'] for b in per_head)
T_trip = Fraction(sum(b[3]['trips'] for b in per_head), len(head))
print('protect foremen first : K* =', K_star, ' T* =', T_star, float(T_star))
print('protect trips first   : K  =', K_trip, ' T  =', T_trip, float(T_trip))
print('per-opening trips under K* schedule:', [b[2]['trips'] for b in per_head])
print('per-opening peaks under K* schedule:', [b[2]['peak'] for b in per_head])
