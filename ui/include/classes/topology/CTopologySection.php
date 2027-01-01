<?php declare(strict_types = 0);
/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**
** This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
** without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
** See the GNU Affero General Public License for more details.
**
** You should have received a copy of the GNU Affero General Public License along with this program.
** If not, see <https://www.gnu.org/licenses/>.
**/


/**
 * Topology types of discovery rules and the LLD macro contract of each topology type.
 *
 * Single source of truth for the UI hint, the Test dialog contract check and export strings. The server-side
 * processing of the rows of a topology type (C) must stay in sync with the data below.
 *
 * A change here needs the same change in src/zabbix_server/lld/lld_topology.c, a case in
 * database/topology/discovery/row_contract_cases.json, and the level 1 test test_contract_tables.php green.
 */
class CTopologySection {

	/**
	 * Macro that may stand in for {#IFINDEX}, only for topology types listed in $snmpindex_fallback.
	 */
	public const SNMPINDEX_MACRO = '{#SNMPINDEX}';

	/**
	 * Topology type definitions:
	 *   export   - export/import string;
	 *   required - macros that must be present and non-empty;
	 *   one_of   - groups of macros, at least one macro of each group must be present and non-empty;
	 *   optional - macros with a defined meaning that are not required;
	 *   numeric  - macros whose value must be an unsigned integer (`ZBX_LLD_TOPO_UINT` of lld_topology.c): a row with another value is invalid (model §5.2, FR-B D-14).
	 */
	private const TYPES = [
		ZBX_TOPOLOGY_SECTION_PORT => [
			'export' => 'PORTS',
			'required' => ['{#IFINDEX}'],
			'one_of' => [],
			'optional' => ['{#IFNAME}', '{#IFDESCR}', '{#IFALIAS}', '{#IFTYPE}', '{#IFMAC}', '{#IFADMINSTATUS}', '{#IFOPERSTATUS}',
				'{#IFSPEED}', '{#LOC_CHASSIS}', '{#LOC_CHASSIS_TYPE}'
			],
			'numeric' => ['{#IFINDEX}']
		],
		ZBX_TOPOLOGY_SECTION_NEIGHBOR => [
			'export' => 'NEIGHBORS',
			'required' => [],
			'one_of' => [['{#IFINDEX}', '{#LOC_PORT_NUM}', '{#IFNAME}'],
				['{#REM_CHASSIS}', '{#REM_MGMT_IP}', '{#REM_MAN_ADDRS}', '{#REM_SYSNAME}']
			],
			'optional' => ['{#LOC_PORT_ID}', '{#LOC_PORT_ID_TYPE}', '{#LOC_PORT_DESC}', '{#REM_CHASSIS_TYPE}',
				'{#REM_PORT}', '{#REM_PORT_TYPE}', '{#REM_PORT_DESC}', '{#REM_SYS_CAP}', '{#REM_SYS_DESC}', '{#LOC_CHASSIS}',
				'{#LOC_CHASSIS_TYPE}', '{#SOURCE}'
			],
			'numeric' => ['{#IFINDEX}', '{#LOC_PORT_NUM}']
		],
		ZBX_TOPOLOGY_SECTION_LEARNED_MACS => [
			'export' => 'LEARNED_MACS',
			'required' => ['{#IFINDEX}'],
			'one_of' => [['{#MAC}', '{#PORT_MAC_COUNT}']],
			'optional' => ['{#VLAN}'],
			'numeric' => ['{#IFINDEX}', '{#PORT_MAC_COUNT}']
		],
		ZBX_TOPOLOGY_SECTION_LAG => [
			'export' => 'LAG',
			'required' => ['{#IFINDEX}', '{#LAG_IFINDEX}'],
			'one_of' => [],
			'optional' => [],
			'numeric' => ['{#IFINDEX}', '{#LAG_IFINDEX}']
		],
		ZBX_TOPOLOGY_SECTION_DEVICE => [
			'export' => 'DEVICE',
			'required' => [],
			'one_of' => [['{#LOC_CHASSIS}', '{#LOC_CDP_DEVICE_ID}', '{#LOC_SYSNAME}']],
			'optional' => ['{#LOC_CHASSIS_TYPE}', '{#LOC_SYS_CAP}'],
			'numeric' => []
		],
		ZBX_TOPOLOGY_SECTION_ADDRESS => [
			'export' => 'ADDRESS',
			'required' => ['{#IP_ADDRESS}', '{#IFINDEX}'],
			'one_of' => [],
			'optional' => ['{#IP_PREFIX}'],
			'numeric' => ['{#IFINDEX}']
		]
	];

	/**
	 * The macro that names the type of a row (model §5.1).
	 */
	public const TYPE_MACRO = '{#TOPOLOGY.TYPE}';

	/**
	 * Without {#TOPOLOGY.TYPE} the type of a row is found by the first of these macros that the row has (model §5.1, rules 2 to 4). The order matters. Kept in sync with the table of
	 * lld_topology_row_type() of lld_topology.c (test_contract_tables.php).
	 */
	private const TYPE_SIGNS = [
		'{#REM_CHASSIS}' => ZBX_TOPOLOGY_SECTION_NEIGHBOR,
		'{#REM_MGMT_IP}' => ZBX_TOPOLOGY_SECTION_NEIGHBOR,
		'{#REM_MAN_ADDRS}' => ZBX_TOPOLOGY_SECTION_NEIGHBOR,
		'{#REM_SYSNAME}' => ZBX_TOPOLOGY_SECTION_NEIGHBOR,
		'{#REM_PORT}' => ZBX_TOPOLOGY_SECTION_NEIGHBOR,
		'{#LOC_PORT_NUM}' => ZBX_TOPOLOGY_SECTION_NEIGHBOR,
		'{#LOC_PORT_ID}' => ZBX_TOPOLOGY_SECTION_NEIGHBOR,
		'{#IFINDEX}' => ZBX_TOPOLOGY_SECTION_PORT,
		'{#LOC_CHASSIS}' => ZBX_TOPOLOGY_SECTION_DEVICE,
		'{#LOC_CDP_DEVICE_ID}' => ZBX_TOPOLOGY_SECTION_DEVICE,
		'{#LOC_SYSNAME}' => ZBX_TOPOLOGY_SECTION_DEVICE
	];

	/**
	 * Topology types for which {#SNMPINDEX} is accepted in place of a missing {#IFINDEX}. Stock IF-MIB interface discovery
	 * rules emit {#SNMPINDEX} = ifIndex; for other topology types {#SNMPINDEX} is a different table index.
	 */
	private const SNMPINDEX_FALLBACK = [ZBX_TOPOLOGY_SECTION_PORT];

	private static function getAllLabels(): array {
		return [
			ZBX_TOPOLOGY_SECTION_PORT => _('Port'),
			ZBX_TOPOLOGY_SECTION_NEIGHBOR => _('Neighbor'),
			ZBX_TOPOLOGY_SECTION_LEARNED_MACS => _('Learned MACs'),
			ZBX_TOPOLOGY_SECTION_LAG => _('LAG membership'),
			ZBX_TOPOLOGY_SECTION_DEVICE => _('Device'),
			ZBX_TOPOLOGY_SECTION_ADDRESS => _('Address')
		];
	}

	/**
	 * Label of a topology type for display; a rule that still has a reserved type (data of an earlier build) is named.
	 */
	public static function getLabel(int $kind): string {
		return self::getAllLabels()[$kind] ?? _('Unknown');
	}

	/**
	 * Contract of a topology type, or null for NONE and unknown topology types.
	 *
	 * @return array|null  ['required' => [], 'one_of' => [[]], 'optional' => [], 'numeric' => [], 'snmpindex_fallback' => bool]
	 */
	public static function getContract(int $kind): ?array {
		if (!array_key_exists($kind, self::TYPES)) {
			return null;
		}

		return [
			'required' => self::TYPES[$kind]['required'],
			'one_of' => self::TYPES[$kind]['one_of'],
			'optional' => self::TYPES[$kind]['optional'],
			'numeric' => self::TYPES[$kind]['numeric'],
			'snmpindex_fallback' => in_array($kind, self::SNMPINDEX_FALLBACK)
		];
	}

	/**
	 * The default mapping of a field of a section (D132, LLD 2.40 §2.2): the field takes the contract macro of its own name; the server reads the table the same way (lld_topology.c), one check
	 * in test_contract_tables.php. A prototype stores a field only when its text differs from this macro, or is '' (not used).
	 */
	public static function getDefaultMacro(int $kind, string $field): ?string {
		return in_array($field, self::mappableFields($kind), true) ? $field : null;
	}

	/**
	 * The macros of a section that a prototype can map: required, one of, optional.
	 */
	public static function mappableFields(int $kind): array {
		$contract = self::getContract($kind);

		return $contract === null ? [] : array_values(array_unique(array_merge($contract['required'], $contract['optional'], ...$contract['one_of'])));
	}

	/**
	 * The fields that may not be "not used": the required macros (Port {#IFINDEX}) and every field of a "one of" group.
	 */
	public static function getFieldsNeverEmpty(int $kind): array {
		$contract = self::getContract($kind);

		return $contract === null ? [] : array_values(array_unique(array_merge($contract['required'], ...$contract['one_of'])));
	}

	/** The name of a source of the step in the text "The walk has no <source> MIB" (FR-C V-26, 2.167): LLDP and CDP as they are written, the others as the step names them. */
	public static function sourceLabel(string $source): string {
		return in_array($source, ['lldp', 'cdp', 'mndp', 'fdb', 'lag'], true) ? strtoupper($source) : $source;
	}

	/** The values of {#TOPOLOGY.TYPE} of a row (model §5.1), by section. */
	private const SECTION_NAMES = [
		ZBX_TOPOLOGY_SECTION_PORT => 'port',
		ZBX_TOPOLOGY_SECTION_NEIGHBOR => 'neighbor',
		ZBX_TOPOLOGY_SECTION_DEVICE => 'device',
		ZBX_TOPOLOGY_SECTION_ADDRESS => 'address'
	];

	/**
	 * Read a tested LLD value of a topology rule (LLD spec sections 2.7 and 4.3, D56, D81, D121): a bare array of rows, or an object with the rows in "data"; the template script adds its result per
	 * source in "topology": {"sources": [{"source", "mib": "found"|"not_found", "dropped"}]}.
	 *
	 * @param string $value  The value as the test gives it.
	 *
	 * @return array|null  null when the value is not LLD JSON; else ['rows' => [...], 'sources' => [['source' => .., 'mib' => .., 'dropped' => ..]]] (no source: the value has no such result, for
	 *                     example a rule without the template script).
	 */
	public static function parseValue(string $value): ?array {
		$value = json_decode($value, true);
		$object = is_array($value) && !array_is_list($value);
		$rows = $object && array_key_exists('data', $value) ? $value['data'] : $value;

		if (!is_array($rows) || !array_is_list($rows)) {
			return null;
		}

		$list = $object ? ($value['topology']['sources'] ?? null) : null;
		$sources = [];

		foreach (is_array($list) ? $list : [] as $source) {
			// D81 item 2: the result of a source means something only when its MIB was checked (as the server does)
			if (is_array($source) && is_string($source['source'] ?? null) && in_array($source['mib'] ?? null, ['found', 'not_found'], true)) {
				$dropped = $source['dropped'] ?? null;
				$sources[] = ['source' => $source['source'], 'mib' => $source['mib'], 'dropped' => is_int($dropped) && $dropped >= 0 ? $dropped : 0];
			}
		}

		return ['rows' => $rows, 'sources' => $sources];
	}

	/**
	 * The type of a row (model §5.1), as lld_topology_row_type() of the server finds it.
	 *
	 * @param array $row          A decoded LLD row.
	 * @param array $path_macros  Macros defined on the rule's LLD macros tab; not evaluated.
	 *
	 * @return int|null  A type; 0: neither a device, a port nor a neighbor; -1: unknown value of {#TOPOLOGY.TYPE};
	 *                   null: the type depends on a macro of the LLD macros tab.
	 */
	public static function rowType(array $row, array $path_macros = []): ?int {
		$value = static fn(string $macro): string => is_scalar($row[$macro] ?? null) ? (string) $row[$macro] : '';
		$type = $value(self::TYPE_MACRO);

		if ($type !== '') {
			$found = array_search($type, self::SECTION_NAMES, true);

			return $found === false ? -1 : $found;
		}

		foreach ([self::TYPE_MACRO => null] + self::TYPE_SIGNS as $macro => $section) {
			if (in_array($macro, $path_macros, true)) {
				return null;
			}

			if ($section !== null && $value($macro) !== '') {
				return $section;
			}
		}

		return 0;
	}

	/**
	 * Check LLD rows against the contract of a topology type.
	 *
	 * @param int   $kind
	 * @param array $rows          Decoded LLD rows.
	 * @param array $path_macros   Macros defined on the rule's LLD macros tab; treated as available, not evaluated.
	 *
	 * @return array  ['rows' => int, 'passed' => int, 'failed' => int, 'snmpindex_fallback_rows' => int,
	 *                 'path_macros' => [], 'failures' => [<requirement> => [<row index>, ...]]]
	 */
	public static function checkRows(int $kind, array $rows, array $path_macros): array {
		$contract = self::getContract($kind);

		$result = [
			'rows' => count($rows),
			'passed' => 0,
			'failed' => 0,
			'snmpindex_fallback_rows' => 0,
			'path_macros' => [],
			'failures' => []
		];

		if ($contract === null) {
			return $result;
		}

		$path_macros = array_fill_keys($path_macros, true);
		$contract_macros = array_merge($contract['required'], $contract['optional'], ...$contract['one_of']);
		$result['path_macros'] = array_values(array_intersect($contract_macros, array_keys($path_macros)));

		$valid_indexes = [];

		// the failures name a row by its key (its index in the value)
		foreach ($rows as $index => $row) {
			$row = is_array($row) ? $row : [];
			$is_available = static fn(string $macro): bool => array_key_exists($macro, $path_macros)
				|| (array_key_exists($macro, $row) && is_scalar($row[$macro]) && (string) $row[$macro] !== '');

			$missing = [];

			// the value of an unsigned integer macro is checked as the server checks it (zbx_is_uint64); the value of {#SNMPINDEX} is the value of {#IFINDEX} when it stands in for it; a value that
			// comes from an LLD macro path of the rule is not evaluated here (as for the other checks)
			foreach ($contract['numeric'] as $macro) {
				$value = null;

				if (array_key_exists($macro, $row) && is_scalar($row[$macro]) && (string) $row[$macro] !== '') {
					$value = (string) $row[$macro];
				}
				elseif (!array_key_exists($macro, $path_macros) && $macro === '{#IFINDEX}' && $contract['snmpindex_fallback']
						&& array_key_exists(self::SNMPINDEX_MACRO, $row) && is_scalar($row[self::SNMPINDEX_MACRO])
						&& (string) $row[self::SNMPINDEX_MACRO] !== '' && !array_key_exists(self::SNMPINDEX_MACRO, $path_macros)) {
					$value = (string) $row[self::SNMPINDEX_MACRO];
				}

				if ($value !== null && !self::isUint64($value)) {
					$missing[] = $macro.' is not an unsigned integer';
				}
			}

			// an address that is no IPv4 or IPv6 address is invalid, as the server checks it (model §5.2, D253)
			if ($kind === ZBX_TOPOLOGY_SECTION_ADDRESS && is_scalar($row['{#IP_ADDRESS}'] ?? null) && (string) $row['{#IP_ADDRESS}'] !== ''
					&& filter_var((string) $row['{#IP_ADDRESS}'], FILTER_VALIDATE_IP) === false) {
				$missing[] = '{#IP_ADDRESS} is not an IP address';
			}

			foreach ($contract['required'] as $macro) {
				if ($is_available($macro)) {
					continue;
				}

				if ($macro === '{#IFINDEX}' && $contract['snmpindex_fallback'] && $is_available(self::SNMPINDEX_MACRO)) {
					$result['snmpindex_fallback_rows']++;
					continue;
				}

				$missing[] = $macro;
			}

			foreach ($contract['one_of'] as $group) {
				// model §5.2 (D200): the remote identity of a neighbor is also given by a port ID of the type macAddress; the run decides whether the MAC can be used
				if (in_array('{#REM_CHASSIS}', $group, true) && $is_available('{#REM_PORT}') && (array_key_exists('{#REM_PORT_TYPE}', $path_macros)
						|| ($row['{#REM_PORT_TYPE}'] ?? null) === 'macAddress')) {
					continue;
				}

				if (!array_filter($group, $is_available)) {
					$missing[] = implode(' | ', $group);
				}
			}

			if ($missing) {
				$result['failed']++;

				foreach ($missing as $requirement) {
					$result['failures'][$requirement][] = $index;
				}
			}
			else {
				$result['passed']++;
				$valid_indexes[] = $index;
			}
		}

		// DEVICE (LLD spec 2.19 §3.5): one device has one identity; more than one valid row gives an empty snapshot, as the server does (lld_topology.c)
		if ($kind === ZBX_TOPOLOGY_SECTION_DEVICE && $result['passed'] > 1) {
			$result['failed'] += $result['passed'];
			$result['failures']['one row expected, '.$result['passed'].' valid rows'] = $valid_indexes;
			$result['passed'] = 0;
		}

		return $result;
	}

	/**
	 * A string that is an unsigned 64-bit integer, as zbx_is_uint64() takes it: digits only, no sign, no space, at most 18446744073709551615.
	 */
	private static function isUint64(string $value): bool {
		if (preg_match('/^[0-9]+$/', $value) !== 1) {
			return false;
		}

		$value = ltrim($value, '0');
		$value = $value === '' ? '0' : $value;

		return strlen($value) < 20 || (strlen($value) === 20 && strcmp($value, '18446744073709551615') <= 0);
	}
}
