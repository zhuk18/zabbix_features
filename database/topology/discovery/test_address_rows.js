#!/usr/bin/env node
// The address rows that the script of "Topology by SNMP" makes from IP-MIB (D253; LLD spec section 4.4). Usage: node test_address_rows.js
'use strict';
const fs = require('fs');
const run = new Function('value', fs.readFileSync(__dirname + '/topology_rows.js', 'utf8'));
let passed = 0, failed = 0;

function check(name, actual, expected) {
	const a = JSON.stringify(actual), e = JSON.stringify(expected);
	if (a === e) {
		passed++;
		console.log('  ok: ' + name);
	}
	else {
		failed++;
		console.log('  FAIL: ' + name + '\n    got      ' + a + '\n    expected ' + e);
	}
}

// the input of the script: one object for each index, as the step "SNMP walk to JSON" gives it
function walk(cells) {
	const rows = {};
	const add = (index, column, value) => {
		rows[index] = rows[index] || {'{#SNMPINDEX}': index};
		rows[index]['{#' + column + '}'] = value;
	};
	add('1', 'IF.TYPE', '6');
	add('5', 'IF.TYPE', '136');
	cells.forEach(cell => add(...cell));
	return JSON.stringify(Object.values(rows));
}

function result(cells) {
	const out = JSON.parse(run(walk(cells)));
	return {
		rows: out.data.filter(row => row['{#TOPOLOGY.TYPE}'] === 'address')
			.map(row => [row['{#IFINDEX}'], row['{#IP_ADDRESS}'], row['{#IP_PREFIX}'] || null]),
		source: out.topology.sources.filter(source => source.source === 'ipaddr')[0]
	};
}

const ipv4 = (address, ifIndex, mask) => [[address, 'IPV4.IF', ifIndex], ...(mask === undefined ? [] : [[address, 'IPV4.MASK', mask]])];
const bytes = '32.1.13.184.0.0.0.0.0.0.0.0.0.0.0.1';      // 2001:db8::1
const pointer = length => '.1.3.6.1.2.1.4.32.1.5.5.2.16.32.1.13.184.0.0.0.0.0.0.0.0.0.0.0.0.' + length;
const ipv6 = (index, ifIndex, prefix) => [[index, 'IPV6.IF', ifIndex], ...(prefix === undefined ? [] : [[index, 'IPV6.PREFIX', prefix]])];

check('two addresses on one port, one on a VLAN interface',
	result([...ipv4('10.0.0.1', '1', '255.255.255.0'), ...ipv4('10.0.1.1', '1', '255.255.254.0'), ...ipv4('192.168.5.1', '5', '255.255.255.255')]).rows,
	[['1', '10.0.0.1', '24'], ['1', '10.0.1.1', '23'], ['5', '192.168.5.1', '32']]);
check('a mask 0.0.0.0, a missing mask and one that is not contiguous: no prefix length',
	result([...ipv4('10.0.0.1', '1', '0.0.0.0'), ...ipv4('10.0.0.2', '1'), ...ipv4('10.0.0.3', '1', '255.0.255.0')]).rows,
	[['1', '10.0.0.1', null], ['1', '10.0.0.2', null], ['1', '10.0.0.3', null]]);
check('loopback, link-local, unspecified and multicast are left out',
	result([...ipv4('127.0.0.1', '1'), ...ipv4('169.254.3.4', '1'), ...ipv4('0.0.0.0', '1'), ...ipv4('224.0.0.5', '1'),
		...ipv6('2.16.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.1', '1'), ...ipv6('2.16.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0', '1'),
		...ipv6('2.16.254.128.0.0.0.0.0.0.0.0.0.0.0.0.0.1', '1'), ...ipv6('2.16.255.2.0.0.0.0.0.0.0.0.0.0.0.0.0.1', '1')]).rows, []);
check('IPv6: the index with the length and without it, the prefix length from the pointer',
	[result(ipv6('2.16.' + bytes, '5', pointer('64'))).rows, result(ipv6('2.' + bytes, '5', pointer('48'))).rows],
	[[['5', '2001:db8:0:0:0:0:0:1', '64']], [['5', '2001:db8:0:0:0:0:0:1', '48']]]);
check('IPv6: a pointer 0.0 gives no prefix length', result(ipv6('2.16.' + bytes, '5', '.0.0')).rows, [['5', '2001:db8:0:0:0:0:0:1', null]]);
check('IPv6: other index forms (IPv4, an address with a zone index) are not read',
	result([...ipv6('1.4.10.0.0.1', '1'), ...ipv6('4.20.' + bytes + '.0.0.0.5', '1')]).rows, []);
const dropped = result([[ '10.0.0.9', 'IPV4.MASK', '255.255.255.0'], ...ipv4('10.0.0.1', '1')]);
check('a row without an ifIndex is dropped and counted', [dropped.rows.length, dropped.source.dropped, dropped.source.mib], [1, 1, 'found']);
const none = result([]);
check('a device without the tables: no rows, the MIB is not found', [none.rows, none.source.mib, none.source.dropped], [[], 'not_found', 0]);

console.log('\n' + (failed ? failed + ' check(s) FAILED' : 'All ' + passed + ' checks passed.'));
process.exit(failed ? 1 : 0);
