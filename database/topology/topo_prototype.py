"""The topology prototype of a discovery rule or rule prototype, for the lab tools and checks. `call(method, params)` is the API call."""


def rule_ids(call, **options):
    """The itemids of the rules that have a topology prototype; options: the filters of topologyprototype.get."""
    return {p['itemid'] for p in call('topologyprototype.get', dict({'output': ['itemid']}, **options))}


def set_topology(call, itemid, on=True):
    """on: the rule has a topology prototype with "Links" and "Discover" on. off: it has no topology prototype."""
    got = call('topologyprototype.get', {'output': ['topology_prototypeid'], 'filter': {'itemid': [itemid]}})
    if not on:
        if got:
            call('topologyprototype.delete', [p['topology_prototypeid'] for p in got])
    elif got:
        call('topologyprototype.update', [{'topology_prototypeid': got[0]['topology_prototypeid'], 'neighbors': 1, 'discover': 0}])
    else:
        call('topologyprototype.create', [{'itemid': itemid}])
