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
 * Export and import of the discovery rule property "topology_type" (LLD spec 2.29 §2.5, §7 "Configuration"): the export writes every
 * stored value, the import refuses the reserved types, a missing key is NONE, "Delete missing" removes a rule of any type.
 *
 * A rule of type 3 or 4 can't be made through the API: the tests make it with SQL on templates of their own and delete them at the end.
 *
 * @onBefore prepareTestData
 * @onAfter  cleanTestData
 */
class testTopologyTypeExportImport extends CAPITest {

	private const PREFIX = 'API topology export ';

	private static array $ids = [];

	private static function createRule(string $hostid, string $key, int $topology_type = ZBX_TOPOLOGY_TYPE_NONE): string {
		$itemid = CDataHelper::call('discoveryrule.create', [
			'hostid' => $hostid,
			'name' => 'Rule '.$key,
			'key_' => $key,
			'type' => ITEM_TYPE_TRAPPER
		])['itemids'][0];

		// the API refuses the reserved types
		if ($topology_type != ZBX_TOPOLOGY_TYPE_NONE) {
			self::setType($itemid, $topology_type);
		}

		return $itemid;
	}

	private static function setType(string $itemid, int $topology_type): void {
		DBexecute('UPDATE items SET topology_type='.$topology_type.' WHERE itemid='.zbx_dbstr($itemid));
	}

	private static function insertSnapshot(string $itemid, string $hostid, int $topology_type): void {
		DBexecute('INSERT INTO topo_lld_snapshot (itemid,hostid,topology_type,clock,rows_hash,rows_json,rows_total,rows_valid)'.
			' VALUES ('.zbx_dbstr($itemid).','.zbx_dbstr($hostid).','.$topology_type.',1,'.zbx_dbstr('hash').','.zbx_dbstr('[]').',0,0)'
		);
	}

	private static function hasSnapshot(string $itemid): bool {
		return CDBHelper::getCount('SELECT NULL FROM topo_lld_snapshot WHERE itemid='.zbx_dbstr($itemid)) == 1;
	}

	private static function template(string $name): string {
		return CDataHelper::call('template.create', [
			'host' => self::PREFIX.$name,
			'groups' => [['groupid' => self::$ids['tpl_groupid']]]
		])['templateids'][0];
	}

	private static function host(string $name, string $templateid): string {
		return CDataHelper::call('host.create', [
			'host' => self::PREFIX.$name,
			'groups' => [['groupid' => self::$ids['groupid']]],
			'templates' => [['templateid' => $templateid]]
		])['hostids'][0];
	}

	/** The rules of a template or host: key => topology type. */
	private function types(string $hostid): array {
		$rules = $this->call('discoveryrule.get', ['output' => ['key_', 'topology_type'], 'hostids' => $hostid])['result'];

		return array_column($rules, 'topology_type', 'key_');
	}

	/** The rule on a host that comes from the template rule. */
	private static function inherited(string $hostid, string $key): string {
		return CDBHelper::getColumn('SELECT itemid FROM items WHERE hostid='.zbx_dbstr($hostid).' AND key_='.zbx_dbstr($key), 'itemid')[0];
	}

	public static function prepareTestData(): void {
		self::$ids['groupid'] = CDataHelper::call('hostgroup.create', ['name' => self::PREFIX.'hosts'])['groupids'][0];
		self::$ids['tpl_groupid'] = CDataHelper::call('templategroup.create', ['name' => self::PREFIX.'templates'])['groupids'][0];

		// A: one rule of type 3. B: one rule of type 4.
		self::$ids['a'] = self::template('A');
		self::createRule(self::$ids['a'], 'topoexp.a.macs', ZBX_TOPOLOGY_TYPE_LEARNED_MACS);
		self::$ids['b'] = self::template('B');
		self::createRule(self::$ids['b'], 'topoexp.b.lag', ZBX_TOPOLOGY_TYPE_LAG);

		// C: a PORTS rule, one linked host.
		self::$ids['c'] = self::template('C');
		self::$ids['c_rule'] = CDataHelper::call('discoveryrule.create', [
			'hostid' => self::$ids['c'], 'name' => 'Ports', 'key_' => 'topoexp.c.ports', 'type' => ITEM_TYPE_TRAPPER,
			'topology_type' => ZBX_TOPOLOGY_TYPE_PORTS
		])['itemids'][0];
		self::$ids['c_host'] = self::host('host C', self::$ids['c']);
		self::$ids['c_host_rule'] = self::inherited(self::$ids['c_host'], 'topoexp.c.ports');

		// D: a rule that stays and a rule of type 3, one linked host with the rule of type 3 too.
		self::$ids['d'] = self::template('D');
		self::$ids['d_keep'] = self::createRule(self::$ids['d'], 'topoexp.d.keep', ZBX_TOPOLOGY_TYPE_NONE);
		self::$ids['d_macs'] = self::createRule(self::$ids['d'], 'topoexp.d.macs', ZBX_TOPOLOGY_TYPE_LEARNED_MACS);
		self::$ids['d_host'] = self::host('host D', self::$ids['d']);
		self::$ids['d_host_macs'] = self::inherited(self::$ids['d_host'], 'topoexp.d.macs');
		self::setType(self::$ids['d_host_macs'], ZBX_TOPOLOGY_TYPE_LEARNED_MACS);
	}

	public static function cleanTestData(): void {
		$hostids = CDBHelper::getColumn('SELECT hostid FROM hosts WHERE host LIKE '.zbx_dbstr(self::PREFIX.'%').
			' AND status<>'.HOST_STATUS_TEMPLATE, 'hostid');
		$templateids = CDBHelper::getColumn('SELECT hostid FROM hosts WHERE host LIKE '.zbx_dbstr(self::PREFIX.'%').
			' AND status='.HOST_STATUS_TEMPLATE, 'hostid');

		if ($hostids) {
			CDataHelper::call('host.delete', $hostids);
		}

		if ($templateids) {
			CDataHelper::call('template.delete', $templateids);
		}

		CDataHelper::call('hostgroup.delete', [self::$ids['groupid']]);
		CDataHelper::call('templategroup.delete', [self::$ids['tpl_groupid']]);
	}

	private function export(array $templateids): string {
		return $this->call('configuration.export', ['format' => 'yaml', 'options' => ['templates' => $templateids]])['result'];
	}

	/** The export of a template with a stored type 3 has the key; the import of that file fails and writes nothing. */
	public function testTopologyTypeExportImport_Type3ExportsAndImportRefuses(): void {
		$before = $this->types(self::$ids['a']);
		$this->assertEquals([ZBX_TOPOLOGY_TYPE_LEARNED_MACS], array_values($before));

		$yaml = $this->export([self::$ids['a']]);
		$this->assertRegExp('/^\s*topology_type: LEARNED_MACS$/m', $yaml);

		$templates = CDBHelper::getCount('SELECT NULL FROM hosts WHERE host LIKE '.zbx_dbstr(self::PREFIX.'%'));

		$this->call('configuration.import', ['format' => 'yaml', 'source' => $yaml, 'rules' => [
			'templates' => ['createMissing' => true, 'updateExisting' => true],
			'discoveryRules' => ['createMissing' => true, 'updateExisting' => true, 'deleteMissing' => true]
		]], 'Invalid tag "/zabbix_export/templates/template(1)/discovery_rules/discovery_rule(1)/topology_type":'.
			' unexpected constant "LEARNED_MACS".'
		);

		$this->assertEquals($before, $this->types(self::$ids['a']), 'The refused import changed the rules.');
		$this->assertEquals($templates, CDBHelper::getCount('SELECT NULL FROM hosts WHERE host LIKE '.zbx_dbstr(self::PREFIX.'%')));
	}

	/** A batch export with a template with a stored type 4 gives both templates. */
	public function testTopologyTypeExportImport_BatchWithType4(): void {
		$yaml = $this->export([self::$ids['a'], self::$ids['b']]);

		$this->assertStringContainsString(self::PREFIX.'A', $yaml);
		$this->assertStringContainsString(self::PREFIX.'B', $yaml);
		$this->assertRegExp('/^\s*topology_type: LEARNED_MACS$/m', $yaml);
		$this->assertRegExp('/^\s*topology_type: LAG$/m', $yaml);
	}

	/** "Update existing" with a file without the key: the rule and the inherited rule get NONE, their snapshots are deleted. */
	public function testTopologyTypeExportImport_MissingKeyIsNoneOverExisting(): void {
		self::insertSnapshot(self::$ids['c_rule'], self::$ids['c'], ZBX_TOPOLOGY_TYPE_PORTS);
		self::insertSnapshot(self::$ids['c_host_rule'], self::$ids['c_host'], ZBX_TOPOLOGY_TYPE_PORTS);
		$this->assertEquals([ZBX_TOPOLOGY_TYPE_PORTS], array_values($this->types(self::$ids['c_host'])));

		$yaml = $this->export([self::$ids['c']]);
		$without = preg_replace('/^\s*topology_type: PORTS\n/m', '', $yaml, -1, $removed);
		$this->assertEquals(1, $removed);

		$this->call('configuration.import', ['format' => 'yaml', 'source' => $without, 'rules' => [
			'templates' => ['updateExisting' => true],
			'discoveryRules' => ['updateExisting' => true]
		]]);

		$this->assertEquals([ZBX_TOPOLOGY_TYPE_NONE], array_values($this->types(self::$ids['c'])));
		$this->assertEquals([ZBX_TOPOLOGY_TYPE_NONE], array_values($this->types(self::$ids['c_host'])));
		$this->assertFalse(self::hasSnapshot(self::$ids['c_rule']), 'The snapshot of the template rule is still there.');
		$this->assertFalse(self::hasSnapshot(self::$ids['c_host_rule']), 'The snapshot of the inherited rule is still there.');
	}

	/** "Delete missing" removes a stored rule of type 3 from the template and the linked host, with their snapshots. */
	public function testTopologyTypeExportImport_DeleteMissingRemovesType3(): void {
		self::insertSnapshot(self::$ids['d_macs'], self::$ids['d'], ZBX_TOPOLOGY_TYPE_LEARNED_MACS);
		self::insertSnapshot(self::$ids['d_host_macs'], self::$ids['d_host'], ZBX_TOPOLOGY_TYPE_LEARNED_MACS);

		$template = $this->call('template.get', ['output' => ['uuid'], 'templateids' => [self::$ids['d']]])['result'][0];
		$keep = $this->call('discoveryrule.get', ['output' => ['uuid'], 'itemids' => [self::$ids['d_keep']]])['result'][0];
		$group = $this->call('templategroup.get', ['output' => ['uuid'], 'groupids' => [self::$ids['tpl_groupid']]])['result'][0];

		$yaml = "zabbix_export:\n  version: '".ZABBIX_EXPORT_VERSION."'\n  template_groups:\n    - uuid: ".$group['uuid']."\n      name: '".
			self::PREFIX."templates'\n  templates:\n    - uuid: ".$template['uuid']."\n      template: '".self::PREFIX."D'\n".
			"      name: '".self::PREFIX."D'\n      groups:\n        - name: '".self::PREFIX."templates'\n      discovery_rules:\n".
			"        - uuid: ".$keep['uuid']."\n          name: 'Rule topoexp.d.keep'\n          type: TRAP\n          key: topoexp.d.keep\n";

		$this->call('configuration.import', ['format' => 'yaml', 'source' => $yaml, 'rules' => [
			'templates' => ['updateExisting' => true],
			'discoveryRules' => ['updateExisting' => true, 'deleteMissing' => true]
		]]);

		$this->assertEquals(['topoexp.d.keep'], array_keys($this->types(self::$ids['d'])));
		$this->assertEquals(['topoexp.d.keep'], array_keys($this->types(self::$ids['d_host'])));
		$this->assertFalse(self::hasSnapshot(self::$ids['d_macs']));
		$this->assertFalse(self::hasSnapshot(self::$ids['d_host_macs']));
		$this->assertEquals(0, CDBHelper::getCount('SELECT NULL FROM items WHERE itemid IN ('.self::$ids['d_macs'].','.
			self::$ids['d_host_macs'].')'
		));
	}

	/** A file of a format before 8.0 has no key: the rules import with NONE. */
	public function testTopologyTypeExportImport_FormatBefore80IsNone(): void {
		$uuid = static fn() => str_replace('-', '', generateUuidV4());

		$yaml = "zabbix_export:\n  version: '7.0'\n  template_groups:\n    - uuid: ".$uuid()."\n      name: '".self::PREFIX."templates 70'\n".
			"  templates:\n    - uuid: ".$uuid()."\n      template: '".self::PREFIX."E'\n      name: '".self::PREFIX."E'\n".
			"      groups:\n        - name: '".self::PREFIX."templates 70'\n      discovery_rules:\n        - uuid: ".$uuid().
			"\n          name: 'Rule 70'\n          type: TRAP\n          key: topoexp.e.old\n";

		$this->call('configuration.import', ['format' => 'yaml', 'source' => $yaml, 'rules' => [
			'template_groups' => ['createMissing' => true],
			'templates' => ['createMissing' => true],
			'discoveryRules' => ['createMissing' => true]
		]]);

		$templateid = $this->call('template.get', ['output' => ['templateid'], 'filter' => ['host' => self::PREFIX.'E']])['result'][0]['templateid'];
		$this->assertEquals(['topoexp.e.old' => ZBX_TOPOLOGY_TYPE_NONE], $this->types($templateid));
	}
}
