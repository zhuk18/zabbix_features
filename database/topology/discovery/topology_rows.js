// Makes the rows of the topology discovery rule from the output of the step "SNMP walk to JSON".
//
// Input: one object for each SNMP index. Its keys are the names of the walk columns ({#IF.NAME}, {#REM.PORT}, ...),
// its values are the text of the walk. An interface and an LLDP port with the same index share one object.
// Output: {"data": [rows with the macros of the topology contract], "topology": {"sources": [...]}}.

var LLDP_CAPABILITIES = ['other', 'repeater', 'bridge', 'wlanAccessPoint', 'router', 'telephone', 'docsisCableDevice',
        'stationOnly'],
    CDP_CAPABILITIES = ['router', 'transBridge', 'srcRouteBridge', 'switch', 'host', 'igmp', 'repeater', 'voip',
        'remotelyManaged', 'cvtaStpDispute', 'twoPortMacRelay'],
    CHASSIS_ID_TYPES = ['', 'chassisComponent', 'interfaceAlias', 'portComponent', 'macAddress', 'networkAddress',
        'interfaceName', 'local'],
    PORT_ID_TYPES = ['', 'interfaceAlias', 'portComponent', 'macAddress', 'networkAddress', 'interfaceName',
        'agentCircuitId', 'local'],
    SOURCES = ['device', 'ports', 'lldp', 'cdp', 'mndp'],
    CONTROL_CHARACTERS = /[\x00-\x08\x0a-\x1f\x7f-\x9f]/;

var columns = {},   // columns[name][index] = text of the walk
    rows = [],
    found = {},
    dropped = 0,
    chassis = '',
    chassisType = '';

// A walk that did not come from the walk[] item can hold bytes that are not UTF-8. The engine reads them as
// characters that can't be written back, and the whole step would fail: they become "?".
function readable(raw) {
    var clean = '',
        replaced = false,
        code,
        i;

    for (i = 0; i < raw.length; i++) {
        code = raw.charCodeAt(i);

        if ((code >= 0xd800 && code <= 0xdfff) || code > 0x10ffff) {
            clean += '?';
            replaced = true;
        }
        else {
            clean += String.fromCharCode(code);
        }
    }

    return replaced ? clean : raw;
}

JSON.parse(value).forEach(function (record) {
    var index = record['{#SNMPINDEX}'];

    Object.keys(record).forEach(function (macro) {
        if (macro === '{#SNMPINDEX}') {
            return;
        }

        var name = macro.slice(2, -1);

        columns[name] = columns[name] || {};

        // A line of the walk without a value is null: the column is in the walk, the cell is not.
        if (record[macro] !== null) {
            columns[name][index] = readable(record[macro]);
        }
    });
});

/* The walk */

function hasColumn(names) {
    return names.some(function (name) {
        return columns[name] !== undefined;
    });
}

function cell(name, index) {
    return columns[name] === undefined ? undefined : columns[name][index];
}

// The indexes that have a value in at least one of the columns.
function indexesOf(names) {
    var indexes = {};

    names.forEach(function (name) {
        Object.keys(columns[name] || {}).forEach(function (index) {
            indexes[index] = true;
        });
    });

    return Object.keys(indexes);
}

/* Values. The walk gives text only: two or more pairs of hex digits are octets, anything else is text. */

function octets(raw) {
    return /^[0-9A-F]{2}( [0-9A-F]{2})+$/.test(raw) ? raw.split(' ') : null;
}

// A binary value (MAC address, network address): aa:bb:cc.
function binary(raw) {
    var pairs;

    if (raw === undefined) {
        return '';
    }

    pairs = octets(raw);

    return pairs ? pairs.join(':').toLowerCase() : raw;
}

// A text value. Octets are text when they are UTF-8 without control characters, else they stay binary.
// Line breaks are allowed in a description.
function text(raw, lineBreaksAllowed) {
    var pairs, length, decoded;

    if (raw === undefined) {
        return '';
    }

    pairs = octets(raw);

    if (!pairs) {
        return raw;
    }

    // Trailing zero bytes are not a part of the text.
    for (length = pairs.length; length > 0 && pairs[length - 1] === '00'; length--);

    if (length === 0) {
        return '';
    }

    try {
        decoded = decodeURIComponent('%' + pairs.slice(0, length).join('%'));
    }
    catch (error) {
        return binary(raw);
    }

    return CONTROL_CHARACTERS.test(lineBreaksAllowed ? decoded.replace(/[\r\n]/g, ' ') : decoded)
        ? binary(raw)
        : decoded;
}

// The description of a neighbor: each run of control characters becomes one space.
function description(raw) {
    return text(raw, true)
        .replace(/ *[\x00-\x1f\x7f-\x9f][\x00-\x20\x7f-\x9f]*/g, ' ')
        .replace(/^ +| +$/g, '');
}

// A number: "up(1)" -> "1".
function number(raw) {
    return raw === undefined ? '' : raw.trim().replace(/^.*\((-?\d+)\)$/, '$1');
}

function integer(raw) {
    return parseInt(number(raw), 10) || 0;
}

// A chassis or port identifier: its subtype says whether it is binary or text.
function identifier(raw, subtype, types) {
    var isBinary = subtype === 0
        ? octets(raw) !== null
        : types[subtype] === 'macAddress' || types[subtype] === 'networkAddress';

    return isBinary ? binary(raw) : text(raw);
}

// The bytes of a bit string or MAC address: pairs of hex digits (BITS adds the names of the set bits after them,
// as "bridge(2)"), or a string whose bytes are all printable.
function bytes(raw) {
    var match = /^([0-9A-F]{2}(?: [0-9A-F]{2})*)(?: [A-Za-z][\w-]*\(\d+\))*$/.exec(raw);

    if (match) {
        return match[1].split(' ').map(function (pair) {
            return parseInt(pair, 16);
        });
    }

    return (encodeURIComponent(raw).match(/%..|./g) || []).map(function (part) {
        return part.length === 3 ? parseInt(part.slice(1), 16) : part.charCodeAt(0);
    });
}

function macAddress(list) {
    return list.map(function (byte) {
        return (byte < 16 ? '0' : '') + byte.toString(16);
    }).join(':');
}

// The names of the bits of LldpSystemCapabilitiesMap: bit 0 is the highest bit of the first byte.
function lldpCapabilities(raw) {
    var first;

    if (raw === undefined) {
        return '';
    }

    first = bytes(raw)[0] || 0;

    return LLDP_CAPABILITIES.filter(function (name, bit) {
        return first & (0x80 >> bit);
    }).join(' ');
}

// cdpCacheCapabilities is read only when it has 4 bytes, as a big-endian number.
function cdpCapabilities(raw) {
    var list, flags;

    if (raw === undefined || (list = bytes(raw)).length !== 4) {
        return '';
    }

    flags = list[2] * 0x100 + list[3];

    return CDP_CAPABILITIES.filter(function (name, bit) {
        return flags & (1 << bit);
    }).join(' ');
}

// "a.b.c.d" from the text or from 4 octets; nothing for 0.0.0.0.
function ipv4(raw) {
    var parts, match;

    if (raw === undefined) {
        return '';
    }

    if (/^[0-9A-F]{2}( [0-9A-F]{2}){3}$/.test(raw)) {
        parts = bytes(raw);
    }
    else if ((match = /^\s*(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(raw))) {
        parts = match.slice(1).map(Number);
    }

    if (!parts || parts.some(function (part) { return part > 255; }) || parts.join('.') === '0.0.0.0') {
        return '';
    }

    return parts.join('.');
}

/* Rows */

function isIndex(value) {
    return /^(0|[1-9]\d{0,18})$/.test(value);
}

// Every row carries the chassis ID of the device itself; a macro without a value is left out.
function addRow(type, macros) {
    var row = {},
        empty = true;

    macros['{#LOC_CHASSIS}'] = chassis;
    macros['{#LOC_CHASSIS_TYPE}'] = chassisType;

    Object.keys(macros).forEach(function (macro) {
        if (macros[macro]) {
            row[macro] = macros[macro];
            empty = false;
        }
    });

    if (!empty) {
        row['{#TOPOLOGY.TYPE}'] = type;
        rows.push(row);
    }
}

// The device itself.
function addDevice() {
    addRow('device', {
        '{#LOC_SYSNAME}': text(cell('LOC.SYSNAME', '0')),
        '{#LOC_CDP_DEVICE_ID}': text(cell('CDP.ID', '0')),
        '{#LOC_SYS_CAP}': lldpCapabilities(cell('LOC.CAP', '0'))
    });
}

// The speed of an interface in Mbit/s: ifHighSpeed. When it is not there or is 0, ifSpeed (bit/s),
// unless that is 0 or its maximum, which says only that the speed is higher.
function speed(index) {
    var high = number(cell('IF.HSPEED', index)),
        low = Number(number(cell('IF.SPEED', index)));

    return (Number(high) === 0 && low && low !== 4294967295) ? String(low / 1000000) : high;
}

// One row for each interface (IF-MIB).
function addPorts() {
    indexesOf(['IF.TYPE']).filter(isIndex).forEach(function (index) {
        addRow('port', {
            '{#IFINDEX}': index,
            '{#IFNAME}': text(cell('IF.NAME', index)),
            '{#IFDESCR}': text(cell('IF.DESCR', index)),
            '{#IFALIAS}': text(cell('IF.ALIAS', index)),
            '{#IFTYPE}': number(cell('IF.TYPE', index)),
            '{#IFMAC}': binary(cell('IF.PHYS', index)),
            '{#IFADMINSTATUS}': number(cell('IF.ADMIN', index)),
            '{#IFOPERSTATUS}': number(cell('IF.OPER', index)),
            '{#IFSPEED}': speed(index)
        });
    });
}

// The management addresses of the neighbors, by "LocalPortNum.RemIndex". They are in the index of
// lldpRemManAddrTable: TimeMark.LocalPortNum.RemIndex.address.
function managementAddresses() {
    var addresses = {};

    function compare(a, b) {
        var left = a.split('.'),
            right = b.split('.'),
            i;

        for (i = 0; i < left.length && i < right.length; i++) {
            if (Number(left[i]) !== Number(right[i])) {
                return Number(left[i]) - Number(right[i]);
            }
        }

        return left.length - right.length;
    }

    indexesOf(['MA']).forEach(function (index) {
        var parts = index.split('.'),
            neighbor = parts[1] + '.' + parts[2];

        if (parts.length > 3) {
            (addresses[neighbor] = addresses[neighbor] || []).push(parts.slice(3).join('.'));
        }
    });

    Object.keys(addresses).forEach(function (neighbor) {
        addresses[neighbor] = addresses[neighbor].sort(compare).map(function (address) {
            return 'lldp:' + address;
        }).join(' ');
    });

    return addresses;
}

// One row for each entry of lldpRemTable, index TimeMark.LocalPortNum.RemIndex. The local port is not resolved
// here: the row has its LLDP number and, from lldpLocPortTable, its ID and description.
function addLldpNeighbors() {
    var addresses = managementAddresses();

    indexesOf(['REM.CTYPE', 'REM.CHASSIS', 'REM.PTYPE', 'REM.PORT', 'REM.PDESC', 'REM.SYSNAME'])
        .forEach(function (index) {
            var parts = index.split('.');

            // Some devices leave the TimeMark out. With another number of parts the row can't be built.
            if (parts.length !== 2 && parts.length !== 3) {
                dropped++;
                return;
            }

            var portNumber = parts[parts.length - 2],
                localPortType = integer(cell('LP.TYPE', portNumber)),
                localPort = cell('LP.ID', portNumber),
                chassisSubtype = integer(cell('REM.CTYPE', index)),
                remoteChassis = cell('REM.CHASSIS', index),
                portSubtype = integer(cell('REM.PTYPE', index)),
                remotePort = cell('REM.PORT', index);

            addRow('neighbor', {
                '{#SOURCE}': 'lldp',
                '{#LOC_PORT_NUM}': isIndex(portNumber) ? portNumber : '',
                '{#LOC_PORT_ID}': identifier(localPort, localPortType, PORT_ID_TYPES),
                '{#LOC_PORT_ID_TYPE}': localPort === undefined ? '' : PORT_ID_TYPES[localPortType],
                '{#LOC_PORT_DESC}': text(cell('LP.DESC', portNumber)),
                '{#REM_CHASSIS}': identifier(remoteChassis, chassisSubtype, CHASSIS_ID_TYPES),
                '{#REM_CHASSIS_TYPE}': remoteChassis === undefined ? '' : CHASSIS_ID_TYPES[chassisSubtype],
                '{#REM_MAN_ADDRS}': parts.length === 3 ? addresses[portNumber + '.' + parts[2]] : '',
                '{#REM_SYSNAME}': text(cell('REM.SYSNAME', index)),
                '{#REM_PORT}': identifier(remotePort, portSubtype, PORT_ID_TYPES),
                '{#REM_PORT_TYPE}': remotePort === undefined ? '' : PORT_ID_TYPES[portSubtype],
                '{#REM_PORT_DESC}': text(cell('REM.PDESC', index)),
                '{#REM_SYS_CAP}': lldpCapabilities(cell('REM.CAP', index)),
                '{#REM_SYS_DESC}': description(cell('REM.SDESC', index))
            });
        });
}

// One row for each entry of cdpCacheTable, index ifIndex.DeviceIndex.
function addCdpNeighbors() {
    indexesOf(['CDP.DEV', 'CDP.PORT', 'CDP.ADDR', 'CDP.ATYPE']).forEach(function (index) {
        var ifIndex = index.split('.')[0],
            address = cell('CDP.ADDR', index),
            port = cell('CDP.PORT', index),
            platform = description(cell('CDP.PLAT', index)),
            version = description(cell('CDP.VER', index));

        if (index.indexOf('.') === -1 || !isIndex(ifIndex)) {
            return;
        }

        addRow('neighbor', {
            '{#SOURCE}': 'cdp',
            '{#IFINDEX}': ifIndex,
            '{#IFNAME}': text(cell('IF.NAME', ifIndex)),
            '{#REM_SYSNAME}': text(cell('CDP.DEV', index)),
            '{#REM_MAN_ADDRS}': address === undefined
                ? ''
                : 'cdp:' + integer(cell('CDP.ATYPE', index)) + ':' + binary(address),
            '{#REM_PORT}': text(port),
            '{#REM_PORT_TYPE}': port === undefined ? '' : 'interfaceName',
            '{#REM_SYS_CAP}': cdpCapabilities(cell('CDP.CAP', index)),
            '{#REM_SYS_DESC}': platform + (platform && version ? ', ' : '') + version
        });
    });
}

// One row for each entry of mtxrNeighborTable (MikroTik), index: a row number.
function addMndpNeighbors() {
    indexesOf(['MNDP.IP', 'MNDP.MAC', 'MNDP.IDENT', 'MNDP.IF']).forEach(function (index) {
        var ifIndex = number(cell('MNDP.IF', index)),
            raw = cell('MNDP.MAC', index),
            mac = raw === undefined ? [] : bytes(raw),
            platform = description(cell('MNDP.PLAT', index)),
            version = description(cell('MNDP.VER', index));

        addRow('neighbor', {
            '{#SOURCE}': 'mndp',
            '{#IFINDEX}': isIndex(ifIndex) ? ifIndex : '',
            '{#REM_CHASSIS}': mac.length === 6 ? macAddress(mac) : '',
            '{#REM_CHASSIS_TYPE}': mac.length === 6 ? 'macAddress' : '',
            '{#REM_MGMT_IP}': ipv4(cell('MNDP.IP', index)),
            '{#REM_SYSNAME}': text(cell('MNDP.IDENT', index)),
            '{#REM_SYS_DESC}': platform + (platform && version ? ', ' : '') + version
        });
    });
}

// A walk without IF-MIB is broken. Another source that is not in the walk gives no rows.
if (!hasColumn(['IF.TYPE'])) {
    throw 'The SNMP walk has no ifType (IF-MIB).';
}

found.device = hasColumn(['LOC.CHASSIS', 'LOC.SYSNAME', 'CDP.ID']);
found.ports = true;
found.lldp = hasColumn(['LP.TYPE', 'LP.ID', 'LP.DESC', 'REM.CTYPE', 'REM.CHASSIS', 'REM.PTYPE', 'REM.PORT',
    'REM.PDESC', 'REM.SYSNAME', 'REM.SDESC', 'REM.CAP']);
found.cdp = hasColumn(['CDP.ATYPE', 'CDP.ADDR', 'CDP.VER', 'CDP.DEV', 'CDP.PORT', 'CDP.PLAT', 'CDP.CAP', 'CDP.RUN']);
found.mndp = hasColumn(['MNDP.IP', 'MNDP.MAC', 'MNDP.VER', 'MNDP.PLAT', 'MNDP.IDENT', 'MNDP.IF']);

if (cell('LOC.CHASSIS', '0') !== undefined) {
    var subtype = integer(cell('LOC.CTYPE', '0'));

    chassis = identifier(cell('LOC.CHASSIS', '0'), subtype, CHASSIS_ID_TYPES);
    chassisType = chassis ? CHASSIS_ID_TYPES[subtype] || '' : '';
}

if (found.device) {
    addDevice();
}

addPorts();

if (found.lldp) {
    addLldpNeighbors();
}

if (found.cdp) {
    addCdpNeighbors();
}

if (found.mndp) {
    addMndpNeighbors();
}

return JSON.stringify({
    data: rows,
    topology: {
        sources: SOURCES.map(function (source) {
            return {
                source: source,
                mib: found[source] ? 'found' : 'not_found',
                dropped: source === 'lldp' ? dropped : 0
            };
        })
    }
});
