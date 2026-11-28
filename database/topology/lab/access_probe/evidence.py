import os
"""Access spec §3.2 evidence hosts of every Device, read from the topo tables (read only). A Device is visible to a user when one evidence host is readable and the host of represented_by is not denied."""
import subprocess

def sql(q):
    out = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout
    return [line.split('\t') for line in out.splitlines() if line]


def evidence():
    devices = {r[0] for r in sql("select id from topo_nodes where type='device'")}
    ev = {d: set() for d in devices}
    repr_host = {}
    for dev, host in sql("select dev.id, t.host_ref from topo_nodes dev join topo_nodes t on t.id=dev.represented_by_node_id where dev.type='device' and t.type='host'"):
        ev[dev].add(host)
        repr_host[dev] = host
    for dev, host in sql("select distinct o.device_id, i.hostid from topo_observations o join items i on i.itemid=o.itemid where o.device_id is not null"):
        if dev in ev:
            ev[dev].add(host)
    reporters = {}      # device -> hosts that report ON it (its own reporters)
    for dev, host in sql("select distinct p.device_id, i.hostid from topo_observations o join items i on i.itemid=o.itemid join topo_nodes p on p.id=o.local_port_id where p.device_id is not null"):
        reporters.setdefault(dev, set()).add(host)
    for dev, host in repr_host.items():
        reporters.setdefault(dev, set()).add(host)
    rows = sql("select e.id, e.type, s.device_id, case when e.type='device_link' then e.dst_id else d.device_id end, "
               "JSON_TYPE(JSON_EXTRACT(e.attrs,'$.last_seen_src')), JSON_TYPE(JSON_EXTRACT(e.attrs,'$.last_seen_dst')) "
               "from topo_edges e join topo_nodes s on s.id=e.src_id left join topo_nodes d on d.id=e.dst_id where e.type in ('physical_link','device_link')")
    for _, t, d1, d2, src, dst in rows:
        if d1 == 'NULL' or d2 == 'NULL' or d1 not in ev or d2 not in ev:
            continue
        if src not in ('NULL', None) and src != 'None':
            ev[d2] |= reporters.get(d1, set())
        if dst not in ('NULL', None) and dst != 'None':
            ev[d1] |= reporters.get(d2, set())
    return ev, repr_host, reporters


def visible(ev, repr_host, readable, denied=()):
    out = set()
    for d, hosts in ev.items():
        if repr_host.get(d) in denied:
            continue
        if hosts & set(readable):
            out.add(d)
    return out
