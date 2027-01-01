<?php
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


require_once __DIR__.'/../include/CAPITest.php';

/**
 * The "Topology by SNMP" template (topology-2-lld-delivery.md "Template Topology by SNMP"): its shape. The template is imported under another name and uuids, so a lab template of the same name is not touched.
 *
 * @onBefore prepareTestData
 * @onAfter  cleanTestData
 */
class testTopologyBySnmpTemplate extends CAPITest {

	private const DIR = __DIR__.'/../../../templates/net/topology_snmp';
	private const COPY = 'API topology by SNMP copy';

	private static array $ids = [];

	private static function makeCopy(string $file, string $name): string {
		$yaml = file_get_contents(self::DIR.'/'.$file);
		$yaml = preg_replace("/^(\s+template: ).*$/m", '$1'."'".$name."'", $yaml);
		$yaml = preg_replace("/^(\s+name: )'Topology by SNMP[^']*'$/m", '$1'."'".$name."'", $yaml);

		return preg_replace_callback('/uuid: [0-9a-f]{32}/', static fn() => 'uuid: '.generateUuidV4(), $yaml);
	}

	private const RULES = [
		'topology.discovery' => 'topology.walk.core'
	];      // LLD spec 2.31 §5: no Learned MACs and no LAG rule in release 1, and no table of theirs in the walk

	public static function prepareTestData(): void {
		self::$ids['groupid'] = CDataHelper::call('templategroup.create', ['name' => 'API topology by SNMP group'])
			['groupids'][0];
	}

	public static function cleanTestData(): void {
		$templateids = CDBHelper::getColumn(
			'SELECT hostid FROM hosts WHERE host LIKE '.zbx_dbstr('API topology by SNMP %').' AND status='.HOST_STATUS_TEMPLATE,
			'hostid'
		);

		if ($templateids) {
			CDataHelper::call('template.delete', $templateids);
		}

		CDataHelper::call('templategroup.delete', [self::$ids['groupid']]);
	}

	public function testTopologyBySnmpTemplate_Import(): void {
		$this->call('configuration.import', [
			'format' => 'yaml',
			'source' => self::makeCopy('template_net_topology_snmp.yaml', self::COPY),
			'rules' => [
				'template_groups' => ['createMissing' => true],
				'templates' => ['createMissing' => true],
				'items' => ['createMissing' => true],
				'discoveryRules' => ['createMissing' => true]
			]
		]);

		self::$ids['templateid'] = $this->call('template.get', [
			'output' => ['templateid'],
			'filter' => ['host' => self::COPY]
		])['result'][0]['templateid'];
	}

	/**
	 * @depends testTopologyBySnmpTemplate_Import
	 */
	public function testTopologyBySnmpTemplate_MasterItems(): void {
		$items = $this->call('item.get', [
			'output' => ['key_', 'type', 'delay', 'history', 'trends', 'value_type', 'snmp_oid'],
			'hostids' => self::$ids['templateid'],
			'selectPreprocessing' => ['type', 'params'],
			'sortfield' => 'key_'
		])['result'];

		$this->assertSame(['topology.walk.core'], array_column($items, 'key_'));

		foreach ($items as $item) {
			$this->assertEquals(ITEM_TYPE_SNMP, $item['type']);
			$this->assertEquals(ITEM_VALUE_TYPE_TEXT, $item['value_type']);
			$this->assertSame('0', $item['history'], 'the master item stores no history');
			$this->assertSame('0', $item['trends']);

			// No preprocessing step at all (LLD spec §7): a discard step would stop values reaching the rules and freeze the snapshot clock.
			$this->assertSame([], $item['preprocessing'], $item['key_'].' has a preprocessing step');
		}

		$this->assertSame('{$TOPOLOGY.INTERVAL}', $items[0]['delay']);

		// The walk carries the OID set of the JavaScript template without the LAG and FDB tables, CISCO-CDP-MIB and the local LLDP scalars.
		$walked = explode(',', substr($items[0]['snmp_oid'], 5, -1));
		$this->assertContains('1.3.6.1.4.1.9.9.23.1.2.1.1', $walked, 'cdpCacheTable');
		$this->assertContains('1.3.6.1.4.1.9.9.23.1.3.1', $walked, 'cdpGlobalRun');
		$this->assertContains('1.0.8802.1.1.2.1.4.1', $walked, 'lldpRemTable');
		$this->assertContains('1.0.8802.1.1.2.1.3.3', $walked, 'lldpLocSysName');
		$this->assertContains('1.0.8802.1.1.2.1.3.6', $walked, 'lldpLocSysCapEnabled');
		$this->assertContains('1.3.6.1.4.1.9.9.23.1.3.4', $walked, 'cdpGlobalDeviceId');
		$this->assertContains('1.0.8802.1.1.2.1.3.1', $walked, 'lldpLocChassisIdSubtype');
		$this->assertContains('1.3.6.1.4.1.14988.1.1.11.1.1', $walked, 'mtxrNeighborTable');

		// release 1 (FR-B D-31): no bridge table (BRIDGE-MIB, Q-BRIDGE-MIB) and no 802.3ad aggregation table
		foreach ($walked as $oid) {
			$this->assertStringStartsNotWith('1.3.6.1.2.1.17.', $oid);
			$this->assertStringStartsNotWith('1.2.840.10006.300.43.', $oid);
		}
	}

	/**
	 * @depends testTopologyBySnmpTemplate_Import
	 */
	public function testTopologyBySnmpTemplate_Rules(): void {
		$rules = $this->call('discoveryrule.get', [
			'output' => ['itemid', 'key_', 'type', 'master_itemid', 'lifetime_type', 'lifetime'],
			'hostids' => self::$ids['templateid'],
			'selectPreprocessing' => ['type', 'params', 'error_handler'],
			'selectLLDMacroPaths' => ['lld_macro', 'path'],
			'sortfield' => 'key_'
		])['result'];

		$masters = array_column($this->call('item.get', [
			'output' => ['itemid', 'key_'],
			'hostids' => self::$ids['templateid']
		])['result'], 'key_', 'itemid');

		$this->assertEqualsCanonicalizing(array_keys(self::RULES), array_column($rules, 'key_'));

		$prototypes = array_column($this->call('topologyprototype.get', [
			'output' => ['itemid', 'neighbors'],
			'hostids' => self::$ids['templateid']
		])['result'], 'neighbors', 'itemid');

		foreach ($rules as $rule) {
			$master = self::RULES[$rule['key_']];

			$this->assertEquals(ITEM_TYPE_DEPENDENT, $rule['type'], $rule['key_']);
			$this->assertEquals(1, $prototypes[$rule['itemid']] ?? null, $rule['key_'].' has a topology prototype with links');
			$this->assertSame($master, $masters[$rule['master_itemid']], $rule['key_'].' master');

			// two steps of Zabbix (LLD spec §4, D221): the columns of the walk, then the script; no custom on-fail and no LLD macro paths
			$this->assertEquals([ZBX_PREPROC_SNMP_WALK_TO_JSON, ZBX_PREPROC_SCRIPT],
				array_column($rule['preprocessing'], 'type'), $rule['key_']);
			$this->assertEquals([ZBX_PREPROC_FAIL_DEFAULT, ZBX_PREPROC_FAIL_DEFAULT],
				array_column($rule['preprocessing'], 'error_handler'), $rule['key_']);

			// each column: a macro of a column (never of the topology contract), an OID under the walk, the value unchanged
			$columns = array_chunk(explode("\n", $rule['preprocessing'][0]['params']), 3);
			$walk = explode(',', substr($this->call('item.get', [
				'output' => ['snmp_oid'],
				'itemids' => $rule['master_itemid']
			])['result'][0]['snmp_oid'], 5, -1));

			foreach ($columns as [$macro, $oid, $format]) {
				$this->assertRegExp('/^\{#(IF|LOC|LP|REM|ADDR|CDP|MNDP|IPV4|IPV6)\.[A-Z]+\}$/', $macro);
				$this->assertSame('0', $format, $macro);
				$this->assertNotEmpty(array_filter($walk, static fn (string $root): bool => str_starts_with($oid.'.', $root.'.')),
					$macro.' is not in the walk');
			}

			$this->assertStringContainsString('{#TOPOLOGY.TYPE}', $rule['preprocessing'][1]['params']);
			$this->assertSame([], $rule['lld_macro_paths'], $rule['key_'].' has LLD macro paths');

			$this->assertEquals(ZBX_LLD_DELETE_AFTER, $rule['lifetime_type']);
			$this->assertSame('7d', $rule['lifetime']);
		}
	}
}
