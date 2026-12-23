"""Task 242 part 1: the topology tables have no index that repeats a unique one (schema.tmpl; the upgrade patches are compared with it by the schema of an upgraded database)."""
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))


def indexes():
    """{table: [(kind, columns)]} of the topology tables of schema.tmpl."""
    out, table = {}, None
    with open(os.path.join(ROOT, 'create', 'src', 'schema.tmpl')) as f:
        for line in f:
            parts = [p for p in line.rstrip('\n').split('|') if p.strip()]
            if parts and parts[0].strip() == 'TABLE':
                name = parts[1].strip()
                table = name if re.match(r'topo_|topology_', name) else None
            elif table and parts and parts[0].strip() in ('INDEX', 'UNIQUE'):
                out.setdefault(table, []).append((parts[0].strip(), parts[2].strip()))
    return out


def test_no_index_repeats_a_unique_one():
    found = indexes()
    assert 'topo_nodes' in found
    repeated = [(t, c) for t, list_ in found.items() for kind, c in list_ if kind == 'INDEX' and ('UNIQUE', c) in list_]
    assert repeated == []
