<?php

declare(strict_types=1);

/**
 * fixture_call.php — task 231 part 1: the "api" step of a C fixture that calls the code of a controller of the page (fixtures_c/README.md section 2). The controllers `topology.ports.bind` and `.unbind` call
 * CTopologyPrototype::bindPort() and unbindPort() (a session is not needed for the code, only for the controller); this does the same call on the lab database `zabbix`, with the lab stub of the API facade.
 * When task 232 builds `topologyport.update`, a fixture calls that method (a "method" step) and this file is not used for the bind.
 *
 *   php fixture_call.php '{"call": "topology.ports.bind", "params": {"id": "123", "if_index": 3}}'      (or "name": "ether3")
 *   php fixture_call.php '{"call": "topology.ports.link", "params": {"id": "123", "dst_id": "456"}}'      a manual link (the page only: topologylink.create is not built)
 *   php fixture_call.php '{"call": "topology.ports.unbind", "params": {"id": "123"}}'
 * Prints one JSON line: {"ok": true, ...result} or {"ok": false, "error": "text"}.
 */

require_once __DIR__.'/bootstrap.php';

$input = json_decode((string) ($argv[1] ?? ''), true);
$params = $input['params'] ?? [];

try {
	switch ($input['call'] ?? '') {
		case 'topology.ports.bind':
			$result = CTopologyPrototype::bindPort((string) $params['id'], array_key_exists('if_index', $params) ? (int) $params['if_index'] : null, '1',
				array_key_exists('name', $params) ? (string) $params['name'] : null);
			break;

		case 'topology.ports.unbind':
			$result = CTopologyPrototype::unbindPort((string) $params['id'], '1');
			break;

		case 'topology.ports.link':
			$result = ['edge_id' => CTopologyPrototype::linkPorts((string) $params['id'], (string) $params['dst_id'], '1')];
			break;

		// task 234: what the page's controllers did before they called the API methods (the domain code, no rights, no audit): a check compares the stored result of the method with it
		case 'topology.ports.create':
			$result = CTopologyPrototype::createPort((string) $params['device_id'], array_intersect_key($params, ['name' => 1, 'description' => 1]), '1');
			break;

		case 'topology.ports.delete':
			$result = CTopologyPrototype::deletePort((string) $params['id'], '1');
			break;

		case 'topology.link.convert':
			CTopologyPrototype::convertManualLink((string) $params['id'], isset($params['far_port_id']) ? (string) $params['far_port_id'] : null, isset($params['keep_port_id']) ? (string) $params['keep_port_id'] : null);
			$result = [];
			break;

		case 'topology.link.remove':
			CTopologyPrototype::removeLink((string) $params['id']);
			$result = [];
			break;

		case 'topology.manual.keep':
			CTopologyPrototype::keepManual((string) $params['edge_id'], (string) $params['device_id'], 'fixture');
			$result = [];
			break;

		// server/048 part 3: the flags that the Device panel reads (`can_deny_host`, `no_host`, `crawl_skipped_duplicate`) for the Devices of the ids
		case 'topology.devices.flags':
			// the page's translation and date helpers are not loaded here: the date of a record is not what is read
			if (!defined('DATE_TIME_FORMAT_SECONDS')) {
				define('DATE_TIME_FORMAT_SECONDS', 'Y-m-d H:i:s');
			}
			if (!function_exists('zbx_date2str')) {
				function zbx_date2str($format, $time = null, ?string $timezone = null) {
					return date($format, $time ?? time());
				}
			}
			$devices = CTopologyPrototype::getDevices(array_map('strval', $params['ids']));
			$result = ['devices' => array_map(static fn (array $d): array => ['id' => (string) $d['id'], 'can_deny_host' => $d['can_deny_host'] ?? false, 'no_host' => isset($d['no_host']), 'crawl_skipped_duplicate' => $d['crawl_skipped_duplicate'] ?? false],
				array_values(array_filter($devices, static fn (array $d): bool => in_array((string) $d['id'], array_map('strval', $params['ids']), true))))];
			break;

		default:
			throw new Exception('no such call: '.($input['call'] ?? ''));
	}

	echo json_encode(['ok' => true] + $result), "\n";
}
catch (Throwable $e) {
	echo json_encode(['ok' => false, 'error' => $e->getMessage()]), "\n";
	exit(1);
}
