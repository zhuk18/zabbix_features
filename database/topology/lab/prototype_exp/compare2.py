#!/usr/bin/env python3
"""P2+ ladder: add the reference's rules one at a time, run 1..3 LLD cycles over 24 orders, compare with the reference."""
import json, os, sys
from collections import Counter
import engines as E
import engines2 as E2
import compare as C

LADDER = [
    ('P2', []),
    ('+mac', ['mac']),
    ('+join', ['mac', 'join']),
    ('+claim', ['mac', 'join', 'claim']),
    ('+corr', ['mac', 'join', 'claim', 'corr']),
    ('+merge', ['mac', 'join', 'claim', 'corr', 'merge']),
    ('+several', ['mac', 'join', 'claim', 'corr', 'merge', 'several']),
    ('+repport', ['mac', 'join', 'claim', 'corr', 'merge', 'several', 'repport']),
    ('+obs', ['mac', 'join', 'claim', 'corr', 'merge', 'several', 'repport', 'obs']),
]
COLS = ['devices', 'duplicate_objects', 'wrong_merge', 'missing_devices', 'phantom_ports_on_reporters',
        'links_matching_ref', 'links_missing', 'links_extra']


def summarize(ms):
    out = {}
    for c in COLS:
        v = [m[c] for m in ms]
        out[c] = f'{min(v)}' if min(v) == max(v) else f'{min(v)}-{max(v)}'
    return out


def main():
    hosts = E.load_hosts()
    rules = E.rules_of(hosts)
    orders = C.orders(rules)
    report = {}
    print(f'reference: {len(C.ref_dev)} devices, {len(C.ref_links)} links; {len(orders)} orders')
    for reshuffle in ((False, True) if '--both' in sys.argv else (False,)):
        print('\n### cycles with', 'a new random order each cycle' if reshuffle else 'the same order each cycle')
        print('config'.ljust(10), 'cyc', ' '.join(c[:13].rjust(13) for c in COLS), 'graphs'.rjust(7), 'fixed'.rjust(6), 'equal_ref'.rjust(9), 'foreign'.rjust(8))
        for label, flags in LADDER:
            for cycles in (1, 2, 3, 6):
                ms, sigs, fixed, eq, foreign = [], Counter(), 0, 0, []
                for i, (name, order) in enumerate(orders.items()):
                    W = E2.run(order, flags, hosts, cycles=cycles, reshuffle=(i if reshuffle else None))
                    m = C.measure(W)
                    ms.append(m)
                    sigs[m['_sig']] += 1
                    if cycles > 1 and W.cycle_sigs[-1] == W.cycle_sigs[-2]:
                        fixed += 1
                    if m['links_missing'] == 0 and m['links_extra'] == 0 and m['duplicate_objects'] == 0 and m['wrong_merge'] == 0 \
                            and m['phantom_ports_on_reporters'] == 0 and m['missing_devices'] == 0:
                        eq += 1
                    foreign.append(W.foreign)
                s = summarize(ms)
                fx = f'{fixed}/{len(orders)}' if cycles > 1 else '-'
                fo = f'{min(foreign)}-{max(foreign)}' if min(foreign) != max(foreign) else str(min(foreign))
                print(label.ljust(10), str(cycles).rjust(3), ' '.join(s[c].rjust(13) for c in COLS), str(len(sigs)).rjust(7), fx.rjust(6),
                      f'{eq}/{len(orders)}'.rjust(9), fo.rjust(8))
                report[f'{"reshuffle" if reshuffle else "same"}|{label}|{cycles}'] = dict(s, graphs=len(sigs), fixed=fx, equal_ref=eq, foreign=fo)
    json.dump(report, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results2.json'), 'w'), indent=1)


if __name__ == '__main__':
    main()
