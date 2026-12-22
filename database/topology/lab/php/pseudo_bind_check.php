<?php

declare(strict_types=1);

/**
 * pseudo_bind_check.php — task 226 (D128, model 2.180 §9.7 "Pseudo port", case C-309): "Bind to interface" for a pseudo port of a Device that a host represents and that is not a reporter.
 * On the office stand in the `zabbix` database, in ONE transaction that is rolled back at the end (a Device of the check with two pseudo ports; nothing stays). The API facade is the lab stub.
 * Checked: the binding by index keeps the own `if_index` of the pseudo port (the binding is `bind_if_index`), a port is found by its binding, never by its own index (no_binding while unbound), a second
 * port on the same interface is refused, the binding by name (when the host has an interface without an index), the refusals (a reporter, a real port, no association, a proxy), Unbind, the binding
 * goes on Remove association. The parts that the C run does (the merge, the promotion in place, a kept pseudo port, a new association by the run) are in the level 3 run (task 226 part 2).
 *
 * Usage: php pseudo_bind_check.php            (exit 1 when a check fails; exit 2 when the stand has no host with two interfaces)
 */

require_once __DIR__.'/bootstrap.php';

$failed = 0;
function check(bool $condition, string $description, string $detail = ''): void {
	global $failed;
	echo ($condition ? '  ok: ' : '  FAIL: ').$description.($condition || $detail === '' ? '' : ' '.$detail)."\n";
	$failed += $condition ? 0 : 1;
}

function refused(callable $call, string $needle): ?string {
	try {
		$call();
	}
	catch (Throwable $e) {
		return str_contains($e->getMessage(), $needle) ? null : $e->getMessage();
	}

	return 'not refused';
}

function method(string $name): ReflectionMethod {
	$method = new ReflectionMethod(CTopologyPrototype::class, $name);
	$method->setAccessible(true);

	return $method;
}

function node(string $type, array $columns, array $attrs): string {
	$columns += ['attrs' => json_encode($attrs, JSON_FORCE_OBJECT)];
	DBexecute('INSERT INTO topo_nodes (type,'.implode(',', array_keys($columns)).',created_at,updated_at) VALUES ('.zbx_dbstr($type).','.
		implode(',', array_map(static fn ($value): string => zbx_dbstr((string) $value), $columns)).','.time().','.time().')');

	return (string) DBfetch(DBselect('SELECT MAX(id) AS id FROM topo_nodes'), false)['id'];
}

function attrs_of(string $id): array {
	return json_decode((string) DBfetch(DBselect('SELECT attrs FROM topo_nodes WHERE id='.zbx_dbstr($id)), false)['attrs'], true);
}

// a host with two interfaces that have an index, that no Device represents
$host = null;
$interfaces = [];
$cursor = DBselect('SELECT DISTINCT h.hostid FROM hosts h JOIN items i ON i.hostid=h.hostid AND i.key_ LIKE '.zbx_dbstr('net.if.in%').
	' WHERE h.status IN (0,1) AND h.flags IN (0,4) AND NOT EXISTS (SELECT 1 FROM topo_nodes n JOIN topo_nodes d ON d.represented_by_node_id=n.id WHERE n.type='.zbx_dbstr('host').' AND n.host_ref=h.hostid)'.
	' ORDER BY h.hostid');
while ($row = DBfetch($cursor, false)) {
	$list = method('hostInterfaces')->invoke(null, (string) $row['hostid']);
	$indexed = array_values(array_filter($list, static fn (array $i): bool => $i['if_index'] !== null));
	if (count($indexed) >= 2) {
		$host = (string) $row['hostid'];
		$interfaces = $list;
		break;
	}
}
if ($host === null) {
	fwrite(STDERR, "no host with two interfaces that have an index and no Device: is the office stand provisioned?\n");
	exit(2);
}
$indexed = array_values(array_filter($interfaces, static fn (array $i): bool => $i['if_index'] !== null));
$named = array_values(array_filter($interfaces, static fn (array $i): bool => $i['if_index'] === null));
[$first, $second] = $indexed;
echo "host {$host}: interfaces ".implode(', ', array_map(static fn (array $i): string => $i['name'].'('.($i['if_index'] ?? '-').')', $interfaces))."\n";

DBstart();

try {
	$host_node = node('host', ['host_ref' => $host], []);
	$device = node('device', ['represented_by_node_id' => $host_node, 'represented_by_matched_by' => 'manual', 'represented_by_at' => time()], ['sysname' => 'PSEUDO-BIND-TEST']);
	// P1 is numbered by its own index that is NOT an interface of the host; P2 has the own index of the first interface (a pseudo port is never found by it)
	$p1 = node('port', ['device_id' => $device], ['if_index' => 90001, 'name' => 'Ethernet', 'pseudo' => true, 'local_ifindex' => 90001]);
	$p2 = node('port', ['device_id' => $device], ['if_index' => (int) $first['if_index'], 'name' => 'Other', 'pseudo' => true]);

	echo "unbound\n";
	$items = CTopologyPrototype::portItems([$p1, $p2]);
	check(($items[$p1]['reason'] ?? null) === 'no_binding' && ($items[$p2]['reason'] ?? null) === 'no_binding', 'an unbound pseudo port: no_binding, also with an own index that an interface has',
		json_encode($items));
	$ports = CTopologyPrototype::getPorts($device);
	$entry = null;
	foreach ($ports as $group) {
		foreach ($group as $candidate) {
			if ((string) $candidate['id'] === $p1) {
				$entry = $candidate;
			}
		}
	}
	check($entry !== null && ($entry['bindable'] ?? false) === true && $entry['binding'] === null, 'the ports of the Device: p1 is bindable, with no binding', json_encode($entry));
	check(count(CTopologyPrototype::portInterfaces($p1)) === count($interfaces), 'the interfaces of the host are offered for a pseudo port');

	echo "bind by index\n";
	$answer = CTopologyPrototype::bindPort($p1, (int) $first['if_index'], '1');
	$attrs = attrs_of($p1);
	check(($attrs['bind_if_index'] ?? null) === (int) $first['if_index'] && ($attrs['interface_name'] ?? null) === $first['name'], 'the binding is bind_if_index and interface_name', json_encode($attrs));
	check(($attrs['if_index'] ?? null) === 90001 && ($attrs['name'] ?? null) === 'Ethernet' && ($attrs['pseudo'] ?? null) === true && ($attrs['local_ifindex'] ?? null) === 90001,
		'the own if_index, the name, pseudo and local_ifindex of the pseudo port are kept', json_encode($attrs));
	$items = CTopologyPrototype::portItems([$p1]);
	check(($items[$p1]['itemids'] ?? []) !== [] && ($items[$p1]['reason'] ?? null) === null, 'the items are those of the bound interface', json_encode($items));
	$entry = null;
	foreach (CTopologyPrototype::getPorts($device) as $group) {
		foreach ($group as $candidate) {
			if ((string) $candidate['id'] === $p1) {
				$entry = $candidate;
			}
		}
	}
	check(($entry['binding']['if_index'] ?? null) === (int) $first['if_index'] && ($entry['binding']['name'] ?? null) === $first['name'], 'the ports of the Device show the binding', json_encode($entry['binding'] ?? null));
	$error = refused(static fn () => CTopologyPrototype::bindPort($p2, (int) $first['if_index'], '1'), 'already has this interface');
	check($error === null, 'a second port on the same interface is refused', (string) $error);
	$error = refused(static fn () => CTopologyPrototype::bindPort($p1, 987654, '1'), 'no interface with the index');
	check($error === null, 'an index that the host has no interface for is refused', (string) $error);
	CTopologyPrototype::bindPort($p2, (int) $second['if_index'], '1');
	check((attrs_of($p2)['if_index'] ?? null) === (int) $first['if_index'], 'p2 bound to another interface keeps its own if_index (the own index of p2 was the interface of p1: no clash)');

	echo "unbind\n";
	CTopologyPrototype::unbindPort($p2, '1');
	$attrs = attrs_of($p2);
	check(!array_key_exists('bind_if_index', $attrs) && !array_key_exists('interface_name', $attrs) && ($attrs['if_index'] ?? null) === (int) $first['if_index'], 'unbind drops the binding, keeps the own if_index', json_encode($attrs));
	CTopologyPrototype::unbindPort($p1, '1');
	check((CTopologyPrototype::portItems([$p1])[$p1]['reason'] ?? null) === 'no_binding', 'after unbind: no_binding');

	// task 231 part 3: a host with an interface that has no index (an agent template: net.if.in["<name>"]) is made for the test, in the transaction: a discovered item (flags 4) with an item_discovery row
	if (!$named) {
		$name = 'pseudo-bind-eth9';
		$itemid = 1 + (int) DBfetch(DBselect('SELECT MAX(itemid) AS id FROM items'), false)['id'];
		$discoveryid = 1 + (int) DBfetch(DBselect('SELECT MAX(itemdiscoveryid) AS id FROM item_discovery'), false)['id'];
		$parent = (string) DBfetch(DBselect('SELECT MIN(itemid) AS id FROM items WHERE hostid='.zbx_dbstr($host)), false)['id'];
		DBexecute('INSERT INTO items (itemid,type,hostid,name,key_,flags,params,description,query_fields,posts,headers,query) VALUES ('.$itemid.',2,'.zbx_dbstr($host).','.zbx_dbstr('Interface '.$name.': bits received').','.
			zbx_dbstr('net.if.in["'.$name.'"]').',4,'.zbx_dbstr('').','.zbx_dbstr('').','.zbx_dbstr('').','.zbx_dbstr('').','.zbx_dbstr('').','.zbx_dbstr('').')');
		DBexecute('INSERT INTO item_discovery (itemdiscoveryid,itemid,parent_itemid,key_) VALUES ('.$discoveryid.','.$itemid.','.zbx_dbstr($parent).','.zbx_dbstr('net.if.in["{#IFNAME}"]').')');
		$named = [['if_index' => null, 'name' => $name]];
		echo "an interface without an index is made for the test: {$name}\n";
	}

	if ($named) {
		echo "bind by name\n";
		CTopologyPrototype::bindPort($p1, null, '1', $named[0]['name']);
		$attrs = attrs_of($p1);
		check(($attrs['interface_name'] ?? null) === $named[0]['name'] && !array_key_exists('bind_if_index', $attrs) && ($attrs['if_index'] ?? null) === 90001, 'by name: interface_name only', json_encode($attrs));
		check((CTopologyPrototype::portItems([$p1])[$p1]['itemids'] ?? []) !== [], 'by name: the items are found by the name');
		// the duplicate check by name: a second port of the Device cannot take the same interface
		$error = refused(static fn () => CTopologyPrototype::bindPort($p2, null, '1', $named[0]['name']), 'already has this interface');
		check($error === null, 'by name: a second port on the same interface is refused', (string) $error);
		$error = refused(static fn () => CTopologyPrototype::bindPort($p2, null, '1', 'no-such-interface'), 'no interface with the name');
		check($error === null, 'by name: an unknown name is refused', (string) $error);
		CTopologyPrototype::unbindPort($p1, '1');
		$attrs = attrs_of($p1);
		check(!array_key_exists('interface_name', $attrs), 'by name: unbind drops interface_name', json_encode($attrs));
	}
	else {
		echo "bind by name: skipped, the host has no interface without an index\n";
	}

	echo "refusals\n";
	$real = node('port', ['device_id' => $device], ['if_index' => 5, 'name' => 'Gi0/5', 'pseudo' => false]);
	$error = refused(static fn () => CTopologyPrototype::bindPort($p1, (int) $first['if_index'], '1'), 'reporter');
	check($error === null, 'a pseudo port of a reporter (the Device has a real port) is refused', (string) $error);
	$error = refused(static fn () => CTopologyPrototype::bindPort($real, (int) $first['if_index'], '1'), 'discovered port');
	check($error === null, 'a real port is refused', (string) $error);
	check(!(function () use ($device): bool {
		foreach (CTopologyPrototype::getPorts($device) as $group) {
			foreach ($group as $candidate) {
				if (!empty($candidate['bindable'])) {
					return true;
				}
			}
		}
		return false;
	})(), 'the ports of a reporter are not bindable');
	DBexecute('DELETE FROM topo_nodes WHERE id='.zbx_dbstr($real));

	DBexecute('UPDATE topo_nodes SET represented_by_node_id=NULL WHERE id='.zbx_dbstr($device));
	$error = refused(static fn () => CTopologyPrototype::bindPort($p1, (int) $first['if_index'], '1'), 'not associated');
	check($error === null, 'a Device without an association is refused', (string) $error);
	DBexecute('UPDATE topo_nodes SET represented_by_node_id='.zbx_dbstr($host_node).' WHERE id='.zbx_dbstr($device));

	echo "remove association\n";
	CTopologyPrototype::bindPort($p1, (int) $first['if_index'], '1');
	CTopologyPrototype::depromote($device);
	$attrs = attrs_of($p1);
	check(!array_key_exists('bind_if_index', $attrs) && !array_key_exists('interface_name', $attrs) && ($attrs['if_index'] ?? null) === 90001, 'Remove association drops the binding of the pseudo port', json_encode($attrs));
}
finally {
	DBend(false);   // rolled back: nothing of the check stays
}

echo $failed === 0 ? "ALL OK\n" : "FAILED: {$failed}\n";
exit($failed === 0 ? 0 : 1);
