"""The 24 processing orders of the offline experiment (compare.orders) over the rules (host, kind): reporter order, reverse, neighbors first, own data first, and 20 random orders (seeds 0 to 19)."""
import random

KIND_ORDER = ('device', 'ports', 'lldp', 'cdp')


def orders(rules, n=20):
    base = sorted(rules, key=lambda r: (r[0], KIND_ORDER.index(r[1])))
    out = {'reporter order': base, 'reverse': list(reversed(base)),
           'neighbors first': [r for r in base if r[1] in ('lldp', 'cdp')] + [r for r in base if r[1] in ('device', 'ports')],
           'own data first': [r for r in base if r[1] in ('device', 'ports')] + [r for r in base if r[1] in ('lldp', 'cdp')]}
    for s in range(n):
        x = list(base)
        random.Random(s).shuffle(x)
        out['random %d' % s] = x
    return out
