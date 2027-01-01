// Makes the rows of the topology discovery rule from the output of the step "SNMP walk to JSON".
//
// Input: one object for each SNMP index. Its keys are the names of the walk columns ({#IF.NAME}, {#REM.PORT}, ...),
// its values are the text of the walk. An interface and an LLDP port with the same index share one object.
// Output: {"data": [rows with the macros of the topology contract], "topology": {"sources": [...]}}.
var CHASSIS_TYPES = ['', 'chassisComponent', 'interfaceAlias', 'portComponent', 'macAddress', 'networkAddress', 'interfaceName', 'local'],
	PORT_TYPES = ['', 'interfaceAlias', 'portComponent', 'macAddress', 'networkAddress', 'interfaceName', 'agentCircuitId', 'local'],
	LLDP_CAPABILITIES = ['other', 'repeater', 'bridge', 'wlanAccessPoint', 'router', 'telephone', 'docsisCableDevice', 'stationOnly'],
	CDP_CAPABILITIES = ['router', 'transBridge', 'srcRouteBridge', 'switch', 'host', 'igmp', 'repeater', 'voip', 'remotelyManaged', 'cvtaStpDispute', 'twoPortMacRelay'];

// rows: by index. tables: the indexes of each table, by the first part of the column name (IF, LP, REM ...).
var rows = {}, tables = {}, result = [], dropped = 0, addresses = {};

// A walk that did not come from the walk[] item can hold bytes that are not UTF-8. The engine reads them as
// characters that can't be written back, and the whole step would fail: they become "?".
function readable(value) {
	var clean = '', from = 0, code, i;
	// Nearly every value is plain ASCII, and one regex tells that quickly. It can also throw on broken bytes.
	try {
		if (/^[\x20-\x7e]*$/.test(value)) return value;
	}
	catch (error) {}
	for (i = 0; i < value.length; i++) {
		code = value.charCodeAt(i);
		if (code >= 0xd800 && (code <= 0xdfff || code === 0xfffd || code > 0x10ffff)) {
			clean += value.substring(from, i) + '?';
			from = i + 1;
		}
	}
	return from ? clean + value.substring(from) : value;
}

JSON.parse(value).forEach(function (row) {
	var index = row['{#SNMPINDEX}'];
	for (var macro in row) {
		if (macro !== '{#SNMPINDEX}') {
			var table = macro.slice(2, macro.indexOf('.'));
			tables[table] = tables[table] || {};
			// A line of the walk without a value is null: the column is in the walk, the cell is not.
			if (row[macro] === null) {
				delete row[macro];
			}
			else {
				row[macro] = readable(row[macro]);
				tables[table][index] = true;
				rows[index] = row;
			}
		}
	}
});

function indexes(table) {
	return Object.keys(tables[table] || {});
}
function has(index, column) {
	return rows[index] !== undefined && '{#' + column + '}' in rows[index];
}
function get(index, column) {
	return rows[index] && rows[index]['{#' + column + '}'] || '';
}

// Octets come as "1A 2B", text as it is.
function isOctets(value) {
	return value.charAt(2) === ' ' && /^[0-9A-F]{2}( [0-9A-F]{2})+$/.test(value);
}
function binary(value) {
	return isOctets(value) ? value.replace(/ /g, ':').toLowerCase() : value;
}
// Octets that are UTF-8 without control characters are text.
function text(value, controls) {
	if (isOctets(value)) {
		// Trailing zero bytes are not a part of the text; a value of zero bytes only is no text.
		var used = value.replace(/( ?00)+$/, '');
		if (used === '') return '';
		try {
			var decoded = decodeURIComponent('%' + used.replace(/ /g, '%'));
			if (!(controls || /[\x00-\x08\x0a-\x1f\x7f-\x9f]/).test(decoded)) return decoded;
		}
		catch (error) {}
	}
	return binary(value);
}
// A description can have several lines; it becomes one.
function description(value) {
	return text(value, /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]/).replace(/ *[\x00-\x1f\x7f-\x9f][\x00-\x20\x7f-\x9f]*/g, ' ').replace(/^ +| +$/g, '');
}
function id(value, type) {
	return type === 'macAddress' || type === 'networkAddress' || !type ? binary(value) : text(value);
}
function number(value) {
	return isNaN(value) ? value.replace(/^.*\((\d+)\)\s*$/, '$1') : value;	// up(1)
}
// Mbit/s: ifHighSpeed, else ifSpeed (bit/s) unless it is 0 or at its maximum.
function speed(high, low) {
	return (high === '' || high === '0') && low > 0 && low !== '4294967295' ? String(low / 1000000) : high;
}
// The bytes of a bit string. A value of the type BITS has the names of the set bits after them: "28 bridge(2)".
function octets(value) {
	value = value.replace(/( [A-Za-z][\w-]*\(\d+\))+$/, '');
	return isOctets(value) || /^[0-9A-F]{2}$/.test(value)
		? value.split(' ').map(function (octet) { return parseInt(octet, 16); })
		: value.split('').map(function (char) { return char.charCodeAt(0); });
}
function lldpCapabilities(value) {
	return LLDP_CAPABILITIES.filter(function (name, bit) { return octets(value)[0] & 128 >> bit; }).join(' ');
}
function cdpCapabilities(value) {
	var o = octets(value);
	return o.length === 4 ? CDP_CAPABILITIES.filter(function (name, bit) { return o[3 - (bit >> 3)] & 1 << bit % 8; }).join(' ') : '';
}
// IP-MIB (D253). A mask gives a prefix length when it is contiguous and not 0.0.0.0.
function prefixOfMask(mask) {
	var bits = mask.split('.').map(function (part) { return ('0000000' + (part & 255).toString(2)).slice(-8); }).join('');
	return /^1+0*$/.test(bits) ? String(bits.indexOf('0') < 0 ? 32 : bits.indexOf('0')) : '';
}
// ipAddressPrefix is a pointer into ipAddressPrefixTable, the prefix length is its last number; 0.0 is none.
function prefixOfPointer(pointer) {
	var part = pointer.split('.'), last = part[part.length - 1];
	return part.length > 3 && last > 0 ? last : '';
}
// loopback, link-local, unspecified and multicast addresses are left out
function usableIpv4(address) {
	var part = address.split('.');
	return part.length === 4 && part[0] !== '127' && part[0] !== '0' && (part[0] | 0) < 224 && !(part[0] === '169' && part[1] === '254');
}
// the index of ipAddressTable: 2.16.<16 bytes> or 2.<16 bytes>; other forms are not read
function ipv6OfIndex(index) {
	var part = index.split('.');
	if (part[0] !== '2' || (part.length !== 17 && !(part.length === 18 && part[1] === '16'))) return '';
	var bytes = part.slice(part.length - 16).map(Number);
	var zero = bytes.slice(0, 15).every(function (byte) { return byte === 0; });
	if ((zero && bytes[15] < 2) || bytes[0] === 255 || (bytes[0] === 254 && (bytes[1] & 192) === 128)) return '';
	var groups = [];
	for (var i = 0; i < 16; i += 2) groups.push((bytes[i] * 256 + bytes[i + 1]).toString(16));
	return groups.join(':');
}
function software(platform, version) {
	return [description(platform), description(version)].filter(String).join(', ');
}
function add(type, row) {
	var out = {'{#TOPOLOGY.TYPE}': type};
	row.LOC_CHASSIS = chassis;
	row.LOC_CHASSIS_TYPE = chassis && chassisType;
	for (var name in row) if (row[name]) out['{#' + name + '}'] = row[name];
	// A device of empty values only is no row.
	if (Object.keys(out).length > 1) result.push(out);
}
function compareIndexes(a, b) {
	a = a.split('.'), b = b.split('.');
	for (var i = 0; i < a.length && i < b.length; i++) if (a[i] !== b[i]) return a[i] - b[i];
	return a.length - b.length;
}

if (!indexes('IF').some(function (index) { return has(index, 'IF.TYPE'); })) throw 'The SNMP walk has no ifType (IF-MIB).';

var chassisType = CHASSIS_TYPES[number(get(0, 'LOC.CTYPE'))] || '', chassis = id(get(0, 'LOC.CHASSIS'), chassisType);

// The source is in the walk when one of its anchors is.
var hasDevice = has(0, 'LOC.CHASSIS') || has(0, 'LOC.SYSNAME') || has(0, 'LOC.CDPID');

if (hasDevice) add('device', {
	LOC_SYSNAME: text(get(0, 'LOC.SYSNAME')),
	LOC_CDP_DEVICE_ID: text(get(0, 'LOC.CDPID')),
	LOC_SYS_CAP: lldpCapabilities(get(0, 'LOC.CAP'))
});

// ifTable, ifXTable: ifIndex
indexes('IF').forEach(function (index) {
	add('port', {
		IFINDEX: index,
		IFNAME: text(get(index, 'IF.NAME')),
		IFDESCR: text(get(index, 'IF.DESCR')),
		IFALIAS: text(get(index, 'IF.ALIAS')),
		IFTYPE: number(get(index, 'IF.TYPE')),
		IFMAC: binary(get(index, 'IF.MAC')),
		IFADMINSTATUS: number(get(index, 'IF.ADMIN')),
		IFOPERSTATUS: number(get(index, 'IF.OPER')),
		IFSPEED: speed(get(index, 'IF.HIGHSPEED'), get(index, 'IF.SPEED'))
	});
});

// lldpRemManAddrTable: TimeMark.LocalPortNum.RemIndex.address
indexes('ADDR').forEach(function (index) {
	var part = index.split('.'), key = part[1] + '.' + part[2];
	(addresses[key] = addresses[key] || []).push(part.slice(3).join('.'));
});

// lldpRemTable: TimeMark.LocalPortNum.RemIndex; some devices leave out the TimeMark
indexes('REM').forEach(function (index) {
	var part = index.split('.');
	if (part.length !== 2 && part.length !== 3) {
		dropped++;
		return;
	}
	var local = part[part.length - 2],
		localType = has(local, 'LP.ID') && PORT_TYPES[number(get(local, 'LP.TYPE'))],
		chassisType = has(index, 'REM.CHASSIS') && CHASSIS_TYPES[number(get(index, 'REM.CTYPE'))],
		portType = has(index, 'REM.PORT') && PORT_TYPES[number(get(index, 'REM.PTYPE'))];
	add('neighbor', {
		SOURCE: 'lldp',
		LOC_PORT_NUM: local,
		LOC_PORT_ID: id(get(local, 'LP.ID'), localType),
		LOC_PORT_ID_TYPE: localType,
		LOC_PORT_DESC: text(get(local, 'LP.DESC')),
		REM_CHASSIS: id(get(index, 'REM.CHASSIS'), chassisType),
		REM_CHASSIS_TYPE: chassisType,
		REM_PORT: id(get(index, 'REM.PORT'), portType),
		REM_PORT_TYPE: portType,
		REM_PORT_DESC: text(get(index, 'REM.PDESC')),
		REM_MAN_ADDRS: part.length === 3 && (addresses[local + '.' + part[2]] || []).sort(compareIndexes)
			.map(function (address) { return 'lldp:' + address; }).join(' '),
		REM_SYSNAME: text(get(index, 'REM.SYSNAME')),
		REM_SYS_CAP: lldpCapabilities(get(index, 'REM.CAP')),
		REM_SYS_DESC: description(get(index, 'REM.SDESC'))
	});
});

// cdpCacheTable: ifIndex.DeviceIndex (cdpGlobalRun, index 0, only says that CDP is there)
indexes('CDP').forEach(function (index) {
	if (index !== '0') add('neighbor', {
		SOURCE: 'cdp',
		IFINDEX: index.split('.')[0],
		IFNAME: text(get(index.split('.')[0], 'IF.NAME')),
		REM_SYSNAME: text(get(index, 'CDP.DEV')),
		REM_PORT: text(get(index, 'CDP.PORT')),
		REM_PORT_TYPE: has(index, 'CDP.PORT') && 'interfaceName',
		REM_MAN_ADDRS: has(index, 'CDP.ADDR') && 'cdp:' + (number(get(index, 'CDP.ATYPE')) || 0) + ':' + binary(get(index, 'CDP.ADDR')),
		REM_SYS_CAP: cdpCapabilities(get(index, 'CDP.CAP')),
		REM_SYS_DESC: software(get(index, 'CDP.PLAT'), get(index, 'CDP.VER'))
	});
});

// mtxrNeighborTable: a row number
indexes('MNDP').forEach(function (index) {
	var mac = get(index, 'MNDP.MAC'), address = get(index, 'MNDP.IP');
	if (!isOctets(mac) || mac.length !== 17) mac = '';
	add('neighbor', {
		SOURCE: 'mndp',
		IFINDEX: get(index, 'MNDP.IF'),
		REM_CHASSIS: binary(mac),
		REM_CHASSIS_TYPE: mac && 'macAddress',
		REM_MGMT_IP: address !== '0.0.0.0' && address,
		REM_SYSNAME: text(get(index, 'MNDP.IDENT')),
		REM_SYS_DESC: software(get(index, 'MNDP.PLAT'), get(index, 'MNDP.VER'))
	});
});

// the addresses of the ports (D253): ipAddrTable for IPv4 (index: the address), ipAddressTable for IPv6
var addressDropped = 0;
function address(ip, ifIndex, prefix) {
	if (ifIndex === '') {
		addressDropped++;
		return;
	}
	var out = {'{#TOPOLOGY.TYPE}': 'address', '{#IP_ADDRESS}': ip, '{#IFINDEX}': ifIndex};
	if (prefix) out['{#IP_PREFIX}'] = prefix;
	result.push(out);
}
indexes('IPV4').forEach(function (index) {
	if (usableIpv4(index)) address(index, get(index, 'IPV4.IF'), prefixOfMask(get(index, 'IPV4.MASK')));
});
indexes('IPV6').forEach(function (index) {
	var ip = ipv6OfIndex(index);
	if (ip) address(ip, get(index, 'IPV6.IF'), prefixOfPointer(get(index, 'IPV6.PREFIX')));
});

function source(name, isThere, dropped) {
	return {source: name, mib: isThere ? 'found' : 'not_found', dropped: dropped || 0};
}
return JSON.stringify({data: result, topology: {sources: [
	source('device', hasDevice),
	source('ports', true),
	source('lldp', tables.LP || tables.REM, dropped),
	source('cdp', tables.CDP),
	source('mndp', tables.MNDP),
	source('ipaddr', tables.IPV4 || tables.IPV6, addressDropped)
]}});
