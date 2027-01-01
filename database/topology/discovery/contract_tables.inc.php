<?php

declare(strict_types=1);

/**
 * contract_tables.inc.php — the two copies of the row contract (topology-1-model.md §5.2 "Two copies, one check", 2.130; LLD §3.2; FR-B D-14), read from the sources and compared.
 *
 *   server:   the tables `topo_<type>[]` and the {#SNMPINDEX} fallback of src/zabbix_server/lld/lld_topology.c (read as text),
 *   frontend: CTopologySection::getContract() of ui/include/classes/topology/CTopologySection.php (the file is loaded by a PHP process of its own, so that a scratch copy can be compared).
 *
 * contract_tables_differences($c_source, $php_class) returns the list of differences as text lines; an empty list means the two copies say the same: the list of topology types (task 144: read from
 * both sources, a type that only one copy has is a difference), and for every type the macros, the required ones, the "one of" groups (as sets of macros: the numbers of the groups are labels), the
 * numeric macros, and the {#SNMPINDEX} macro with the types it stands in for.
 * No database, no server, no login. Used by test_contract_tables.php and by lab/php/row_contract_frontend.php.
 */

/**
 * The server copy: type => macro => [required, group, numeric]; and the {#SNMPINDEX} macro and the types it stands in for.
 */
function contract_server_copy(string $c_path): array {
	$source = (string) file_get_contents($c_path);
	$tables = [];
	$names = [];      // type number => name of the constant (PORTS, ...)

	// the types: `#define ZBX_TOPOLOGY_SECTION_<NAME> <n>` and the switch of lld_topology_contract(): `case ZBX_TOPOLOGY_SECTION_<NAME>: return topo_<x>;`
	preg_match_all('/#define\s+ZBX_TOPOLOGY_SECTION_([A-Z_]+)\s+(\d+)/', $source, $defines, PREG_SET_ORDER);
	$number_of = [];

	foreach ($defines as $define) {
		$number_of[$define[1]] = (int) $define[2];
	}

	if (!preg_match('/lld_topology_contract\(int (?:section|topology_type)\)\s*\{\s*switch.*?\n\t\}\n\}/s', $source, $switch)) {
		throw new RuntimeException('no lld_topology_contract() in '.$c_path);
	}

	preg_match_all('/case\s+ZBX_TOPOLOGY_SECTION_([A-Z_]+):\s*return\s+(topo_[a-z_]+);/', $switch[0], $cases, PREG_SET_ORDER);

	foreach ($cases as $case) {
		if (!isset($number_of[$case[1]])) {
			throw new RuntimeException('the type '.$case[1].' has no #define in '.$c_path);
		}

		$type = $number_of[$case[1]];
		$names[$type] = $case[1];

		if (!preg_match('/'.$case[2].'\[\] = \{(.*?)\n\};/s', $source, $block)) {
			throw new RuntimeException('no table '.$case[2].' in '.$c_path);
		}

		preg_match_all('/\{"(\{#[A-Z_]+\})",\s*"[a-z_]+",\s*ZBX_LLD_TOPO_(STR|UINT|IP|PREFIX),\s*(\d),\s*(\d),/', $block[1], $rows, PREG_SET_ORDER);
		$tables[$type] = [];

		foreach ($rows as $row) {
			$tables[$type][$row[1]] = ['required' => (int) $row[3], 'group' => (int) $row[4], 'numeric' => $row[2] === 'UINT'];
		}
	}

	$macro = preg_match('/#define\s+ZBX_LLD_TOPO_SNMPINDEX_MACRO\s+"([^"]+)"/', $source, $m) ? $m[1] : null;
	$fallback = [];

	// the fallback sits in lld_topology_row_build: `"if_index" ... ZBX_TOPOLOGY_SECTION_<NAME> == topology_type` then a read of the SNMPINDEX macro
	if (preg_match_all('/"if_index"\)\s*&&\s*((?:\(?\s*ZBX_TOPOLOGY_SECTION_[A-Z_]+\s*==\s*(?:section|topology_type)\s*\)?\s*(?:\|\|\s*)?)+)\)\s*\{\s*values\[n\]\s*=\s*lld_topology_macro_get\(entry,\s*(?:NULL,\s*)?ZBX_LLD_TOPO_SNMPINDEX_MACRO\)/s',
			$source, $conditions)) {
		preg_match_all('/ZBX_TOPOLOGY_SECTION_([A-Z_]+)/', $conditions[1][0], $fallback_names);

		foreach ($fallback_names[1] as $name) {
			if (isset($number_of[$name])) {
				$fallback[] = $number_of[$name];
			}
		}
	}

	sort($fallback);

	return ['tables' => $tables, 'names' => $names, 'snmpindex_macro' => $macro, 'snmpindex_types' => $fallback];
}

/**
 * The frontend copy, from the class file in a PHP process of its own: the same shape as the server copy.
 */
function contract_frontend_copy(string $php_path, string $defines_path): array {
	$code = 'require '.var_export($defines_path, true).'; require '.var_export($php_path, true).';'.
		'$out = ["tables" => [], "snmpindex_macro" => CTopologySection::SNMPINDEX_MACRO, "snmpindex_types" => []];'.
		'foreach (array_keys((new ReflectionClassConstant("CTopologySection", "TYPES"))->getValue()) as $t) { $c = CTopologySection::getContract($t); $f = [];'.
		' foreach ($c["required"] as $m) { $f[$m] = ["required" => 1, "group" => 0, "numeric" => false]; }'.
		' foreach ($c["one_of"] as $i => $g) { foreach ($g as $m) { $f[$m] = ["required" => 0, "group" => $i + 1, "numeric" => false]; } }'.
		' foreach ($c["optional"] as $m) { $f[$m] = ["required" => 0, "group" => 0, "numeric" => false]; }'.
		' foreach ($c["numeric"] as $m) { $f[$m] = ($f[$m] ?? ["required" => 0, "group" => 0]); $f[$m]["numeric"] = true; }'.
		' $out["tables"][$t] = $f; if ($c["snmpindex_fallback"]) { $out["snmpindex_types"][] = $t; } }'.
		'echo json_encode($out);';
	$result = proc_open([PHP_BINARY, '-r', $code], [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
	$stdout = stream_get_contents($pipes[1]);
	$stderr = stream_get_contents($pipes[2]);
	proc_close($result);
	$decoded = json_decode($stdout, true);

	if (!is_array($decoded)) {
		throw new RuntimeException('cannot read '.$php_path.': '.trim($stderr));
	}

	foreach ($decoded['tables'] as $type => $macros) {
		$decoded['tables'][(int) $type] = $macros;
	}

	sort($decoded['snmpindex_types']);

	return $decoded;
}

function contract_shape(array $macros): array {
	$groups = [];

	foreach ($macros as $macro => $d) {
		if ($d['group'] !== 0) {
			$groups[$d['group']][] = $macro;
		}
	}

	foreach ($groups as &$members) {
		sort($members);
	}
	unset($members);

	$groups = array_map(static fn (array $members): string => implode('|', $members), $groups);
	sort($groups);
	$names = array_keys($macros);
	sort($names);
	$numeric = array_keys(array_filter($macros, static fn (array $d): bool => $d['numeric']));
	sort($numeric);
	$required = array_keys(array_filter($macros, static fn (array $d): bool => $d['required'] === 1));
	sort($required);

	return ['macros' => $names, 'numeric' => $numeric, 'required' => $required, 'groups' => $groups];
}

function contract_tables_differences(string $c_path, string $php_path, string $defines_path): array {
	$server = contract_server_copy($c_path);
	$front = contract_frontend_copy($php_path, $defines_path);
	$differences = [];
	$types = array_unique(array_merge(array_keys($server['tables']), array_keys($front['tables'])));
	sort($types);
	$name = static fn (int $type): string => $server['names'][$type] ?? ('type '.$type);

	foreach ($types as $type) {
		$label = $name($type);

		if (!isset($server['tables'][$type])) {
			$differences[] = 'topology type '.$type.': in CTopologySection, not in the server table';
			continue;
		}

		if (!isset($front['tables'][$type])) {
			$differences[] = 'topology type '.$type.' ('.$label.'): in the server table, not in CTopologySection';
			continue;
		}

		$s = contract_shape($server['tables'][$type]);
		$f = contract_shape($front['tables'][$type]);

		foreach (array_diff($s['macros'], $f['macros']) as $macro) {
			$differences[] = $label.' '.$macro.': in the server table, not in CTopologySection';
		}

		foreach (array_diff($f['macros'], $s['macros']) as $macro) {
			$differences[] = $label.' '.$macro.': in CTopologySection, not in the server table';
		}

		foreach (['numeric' => 'numeric macros', 'required' => 'required macros'] as $key => $what) {
			if ($s[$key] !== $f[$key]) {
				$differences[] = $label.': '.$what.' differ: server '.implode(' ', $s[$key]).'; frontend '.implode(' ', $f[$key]);
			}
		}

		if ($s['groups'] !== $f['groups']) {
			$differences[] = $label.': "one of" groups differ: server '.implode(' ; ', $s['groups']).'; frontend '.implode(' ; ', $f['groups']);
		}
	}

	if ($server['snmpindex_macro'] !== $front['snmpindex_macro']) {
		$differences[] = 'the {#SNMPINDEX} macro differs: server '.json_encode($server['snmpindex_macro']).'; frontend '.json_encode($front['snmpindex_macro']);
	}

	if ($server['snmpindex_types'] !== $front['snmpindex_types']) {
		$differences[] = 'the {#SNMPINDEX} fallback for {#IFINDEX} differs: server types '.json_encode(array_map($name, $server['snmpindex_types'])).
			'; frontend types '.json_encode(array_map($name, $front['snmpindex_types']));
	}

	return $differences;
}

/**
 * Task 144 (D12 item 3): every macro of the server tables is used in at least one case of row_contract_cases.json (a row of the case has the macro, the case has the type of the table), so that
 * a macro that is added to a table (the rule of model §5.2: "a case in row_contract_cases.json") has its case. Returns the macros without a case as "TYPE {#MACRO}" lines.
 */
function contract_macros_without_case(string $c_path, array $cases): array {
	$server = contract_server_copy($c_path);
	$used = [];

	foreach ($cases as $case) {
		foreach ($case['rows'] as $row) {
			foreach (array_keys($row) as $macro) {
				$used[(int) $case['type']][$macro] = true;
			}
		}
	}

	$missing = [];

	foreach ($server['tables'] as $type => $macros) {
		foreach (array_keys($macros) as $macro) {
			if (!isset($used[$type][$macro])) {
				$missing[] = ($server['names'][$type] ?? 'type '.$type).' '.$macro;
			}
		}
	}

	return $missing;
}
