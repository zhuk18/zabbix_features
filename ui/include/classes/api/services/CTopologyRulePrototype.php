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
 * Topology prototypes (task 210; topology-configuration-options-2026-12-14.md section 5, step a): one prototype per discovery rule or
 * discovery rule prototype (LLD spec section 2.1). The one of a discovered rule is made by LLD from its rule prototype: read-only.
 * A prototype maps the rows of its rule to the evidence of one kind (Device, Ports, Neighbors): for each contract field of the kind
 * (CTopologyType) a text with LLD macros or a constant; a field that is not set keeps the contract macro. The rows become the snapshot of
 * the rule as with the Topology type, and the run reads them unchanged. A rule has either a Topology type or a topology prototype.
 * The model of the API and of the inheritance is the item prototype, the child table (fields) is the host prototype's pattern.
 */
class CTopologyRulePrototype extends CApiService {

	public const ACCESS_RULES = [
		'get' => ['min_user_type' => USER_TYPE_ZABBIX_USER],
		'create' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN],
		'update' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN],
		'delete' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN]
	];

	protected $tableName = 'topology_prototype';
	protected $tableAlias = 'tp';
	protected $sortColumns = ['topology_prototypeid', 'itemid', 'kind'];

	public const OUTPUT_FIELDS = ['topology_prototypeid', 'itemid', 'templateid', 'kind', 'source', 'source_macro', 'discover',
		'name_template', 'key_template', 'uuid'
	];

	public const SOURCE_MACRO = 0;
	public const SOURCE_LLDP = 1;
	public const SOURCE_CDP = 2;

	public const DISCOVER = 0;
	public const NO_DISCOVER = 1;

	/**
	 * The kinds a prototype can have: the topology types Ports, Neighbors, Device (the reserved types are not offered).
	 */
	public static function getKinds(): array {
		return [ZBX_TOPOLOGY_TYPE_PORTS, ZBX_TOPOLOGY_TYPE_NEIGHBORS, ZBX_TOPOLOGY_TYPE_DEVICE];
	}

	/**
	 * The contract fields (LLD macros) of a kind that a prototype can map: required, one of, optional.
	 */
	public static function getContractFields(int $kind): array {
		$contract = CTopologyType::getContract($kind);

		if ($contract === null) {
			return [];
		}

		$fields = array_merge($contract['required'], $contract['optional']);

		foreach ($contract['one_of'] as $group) {
			$fields = array_merge($fields, $group);
		}

		return array_values(array_unique($fields));
	}

	/**
	 * @param array $options
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function get(array $options = []) {
		$api_input_rules = ['type' => API_OBJECT, 'fields' => [
			// filter
			'topology_prototypeids' =>	['type' => API_IDS, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'default' => null],
			'discoveryids' =>			['type' => API_IDS, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'default' => null],
			'hostids' =>				['type' => API_IDS, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'default' => null],
			'inherited' =>				['type' => API_BOOLEAN, 'flags' => API_ALLOW_NULL, 'default' => null],
			'filter' =>					['type' => API_FILTER, 'flags' => API_ALLOW_NULL, 'default' => null, 'fields' => ['topology_prototypeid', 'itemid', 'templateid', 'kind', 'source', 'discover']],
			// output
			'output' =>					['type' => API_OUTPUT, 'in' => implode(',', self::OUTPUT_FIELDS), 'default' => API_OUTPUT_EXTEND],
			'countOutput' =>			['type' => API_FLAG, 'default' => false],
			'selectFields' =>			['type' => API_OUTPUT, 'flags' => API_ALLOW_NULL | API_ALLOW_COUNT, 'in' => 'name,value', 'default' => null],
			'selectDiscoveryRule' =>	['type' => API_OUTPUT, 'flags' => API_ALLOW_NULL, 'in' => 'itemid,name,key_,hostid', 'default' => null],
			'selectDiscoveryRulePrototype' => ['type' => API_OUTPUT, 'flags' => API_ALLOW_NULL, 'in' => 'itemid,name,key_,hostid', 'default' => null],
			// sort and limit
			'sortfield' =>				['type' => API_STRINGS_UTF8, 'flags' => API_NORMALIZE, 'in' => implode(',', $this->sortColumns), 'uniq' => true, 'default' => []],
			'sortorder' =>				['type' => API_SORTORDER, 'default' => []],
			'limit' =>					['type' => API_INT32, 'flags' => API_ALLOW_NULL, 'in' => '1:'.ZBX_MAX_INT32, 'default' => null],
			// flags
			'editable' =>				['type' => API_BOOLEAN, 'default' => false],
			'preservekeys' =>			['type' => API_BOOLEAN, 'default' => false]
		]];

		if (!CApiInputValidator::validate($api_input_rules, $options, '/', $error)) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $error);
		}

		$from = 'topology_prototype tp';
		$where = [];

		if ($options['topology_prototypeids'] !== null) {
			$where[] = dbConditionId('tp.topology_prototypeid', $options['topology_prototypeids']);
		}

		if ($options['discoveryids'] !== null) {
			$where[] = dbConditionId('tp.itemid', $options['discoveryids']);
		}

		if ($options['hostids'] !== null) {
			$from .= ',items i';
			$where[] = 'tp.itemid=i.itemid';
			$where[] = dbConditionId('i.hostid', $options['hostids']);
		}

		if ($options['inherited'] !== null) {
			$where[] = $options['inherited'] ? 'tp.templateid IS NOT NULL' : 'tp.templateid IS NULL';
		}

		if ($options['filter'] !== null) {
			foreach ($options['filter'] as $field => $values) {
				if ($values !== null) {
					$where[] = in_array($field, ['topology_prototypeid', 'itemid', 'templateid'])
						? dbConditionId('tp.'.$field, (array) $values)
						: dbConditionInt('tp.'.$field, array_map('intval', (array) $values));
				}
			}
		}

		$sql = 'SELECT tp.topology_prototypeid FROM '.$from.($where ? ' WHERE '.implode(' AND ', $where) : '');

		$result = [];
		$rules = [];

		$db_res = DBselect($sql, $options['limit']);

		while ($row = DBfetch($db_res)) {
			$result[$row['topology_prototypeid']] = $row;
		}

		if ($result) {
			// the rights of the discovery rule: readable (or editable) rule, or the prototype is not given
			$itemids = array_unique(array_column(DB::select('topology_prototype', [
				'output' => ['itemid'],
				'filter' => ['topology_prototypeid' => array_keys($result)]
			]), 'itemid'));

			$rules = self::getRules(array_values($itemids), $options['editable']);

			$db_rows = DB::select('topology_prototype', [
				'output' => self::OUTPUT_FIELDS,
				'filter' => ['topology_prototypeid' => array_keys($result)]
			]);

			$result = [];

			foreach ($db_rows as $row) {
				if (array_key_exists($row['itemid'], $rules)) {
					$result[$row['topology_prototypeid']] = $row;
				}
			}
		}

		if ($options['countOutput']) {
			return (string) count($result);
		}

		if ($options['sortfield']) {
			$this->sortResult($result, $options['sortfield'], $options['sortorder']);
		}

		if ($result) {
			$result = $this->addRelatedObjects($options, $result);

			if ($options['output'] !== API_OUTPUT_EXTEND) {
				$result = $this->unsetExtraFields($result, ['itemid', 'templateid', 'kind', 'source', 'source_macro',
					'discover', 'name_template', 'key_template', 'uuid'
				], $options['output']);
			}
		}

		return $options['preservekeys'] ? $result : array_values($result);
	}

	protected function addRelatedObjects(array $options, array $result): array {
		$result = parent::addRelatedObjects($options, $result);

		if ($options['selectFields'] !== null) {
			foreach ($result as &$row) {
				$row['fields'] = [];
			}
			unset($row);

			$db_fields = DB::select('topology_prototype_field', [
				'output' => ['topology_prototypeid', 'name', 'value'],
				'filter' => ['topology_prototypeid' => array_keys($result)],
				'sortfield' => ['topology_prototype_fieldid']
			]);

			foreach ($db_fields as $f) {
				$result[$f['topology_prototypeid']]['fields'][] = ['name' => $f['name'], 'value' => $f['value']];
			}

			if ($options['selectFields'] === API_OUTPUT_COUNT) {
				foreach ($result as &$row) {
					$row['fields'] = (string) count($row['fields']);
				}
				unset($row);
			}
		}

		// as with host prototypes: the parent is under one of the two keys, the other one is empty
		foreach (['selectDiscoveryRule' => ['discoveryRule', API::DiscoveryRule()],
				'selectDiscoveryRulePrototype' => ['discoveryRulePrototype', API::DiscoveryRulePrototype()]
				] as $option => [$key, $api]) {
			if ($options[$option] === null) {
				continue;
			}

			$rules = $api->get([
				'output' => $options[$option],
				'itemids' => array_column($result, 'itemid'),
				'preservekeys' => true
			]);

			foreach ($result as &$row) {
				$row[$key] = $rules[$row['itemid']] ?? [];
			}
			unset($row);
		}

		return $result;
	}

	/**
	 * @param array $topology_prototypes
	 *
	 * @throws APIException
	 *
	 * @return array
	 */
	public function create(array $topology_prototypes): array {
		self::validateCreate($topology_prototypes);

		$ids = DB::insert('topology_prototype', $topology_prototypes);

		foreach ($topology_prototypes as $i => &$tp) {
			$tp['topology_prototypeid'] = $ids[$i];
		}
		unset($tp);

		self::updateFields($topology_prototypes);

		self::inherit($ids);

		self::addAuditLog(CAudit::ACTION_ADD, CAudit::RESOURCE_TOPOLOGY_PROTOTYPE, self::auditObjects($topology_prototypes));

		return ['topology_prototypeids' => $ids];
	}

	/**
	 * @param array $topology_prototypes
	 *
	 * @throws APIException
	 */
	private static function validateCreate(array &$topology_prototypes): void {
		$api_input_rules = ['type' => API_OBJECTS, 'flags' => API_NOT_EMPTY, 'uniq' => [['itemid']], 'fields' => [
			'itemid' =>			['type' => API_ID, 'flags' => API_REQUIRED],
			'kind' =>			['type' => API_INT32, 'flags' => API_REQUIRED, 'in' => implode(',', self::getKinds())],
			'source' =>			['type' => API_INT32, 'in' => implode(',', [self::SOURCE_MACRO, self::SOURCE_LLDP, self::SOURCE_CDP]), 'default' => self::SOURCE_MACRO],
			'source_macro' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype', 'source_macro'), 'default' => DB::getDefault('topology_prototype', 'source_macro')],
			'discover' =>		['type' => API_INT32, 'in' => implode(',', [self::DISCOVER, self::NO_DISCOVER]), 'default' => self::DISCOVER],
			'name_template' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype', 'name_template'), 'default' => DB::getDefault('topology_prototype', 'name_template')],
			'key_template' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype', 'key_template'), 'default' => DB::getDefault('topology_prototype', 'key_template')],
			'uuid' =>			['type' => API_UUID],
			'fields' =>			['type' => API_OBJECTS, 'uniq' => [['name']], 'default' => [], 'fields' => [
				'name' =>			['type' => API_STRING_UTF8, 'flags' => API_REQUIRED | API_NOT_EMPTY, 'length' => DB::getFieldLength('topology_prototype_field', 'name')],
				'value' =>			['type' => API_STRING_UTF8, 'flags' => API_REQUIRED, 'length' => DB::getFieldLength('topology_prototype_field', 'value')]
			]]
		]];

		if (!CApiInputValidator::validate($api_input_rules, $topology_prototypes, '/', $error)) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $error);
		}

		self::checkRules($topology_prototypes);

		foreach ($topology_prototypes as $i => &$tp) {
			self::checkContent($tp, '/'.($i + 1));
			$tp['templateid'] = null;
		}
		unset($tp);

		self::addUuid($topology_prototypes);
	}

	/**
	 * The discovery rules and discovery rule prototypes of the given ids that the user can read (or edit): itemid => itemid, name,
	 * flags. API::DiscoveryRule() gives the rules (also the discovered ones), API::DiscoveryRulePrototype() the rule prototypes (also
	 * the discovered ones). The rights are those of the host or template.
	 */
	private static function getRules(array $itemids, bool $editable): array {
		$options = [
			'output' => ['itemid', 'name', 'flags'],
			'itemids' => $itemids,
			'editable' => $editable,
			'preservekeys' => true
		];

		return API::DiscoveryRule()->get($options) + API::DiscoveryRulePrototype()->get($options);
	}

	/**
	 * Is the rule one that LLD made (a discovered rule or a discovered rule prototype)? Its topology prototype follows the one of its
	 * rule prototype and is not changed by a user.
	 */
	private static function isDiscovered(array $rule): bool {
		return ($rule['flags'] & ZBX_FLAG_DISCOVERY_CREATED) != 0;
	}

	/**
	 * The parents: exist, can be edited, are discovery rules or discovery rule prototypes (not discovered ones), have no topology
	 * prototype yet (the kind lives on the prototype only, task 214).
	 */
	private static function checkRules(array $topology_prototypes, array $db_topology_prototypes = []): void {
		$itemids = array_values(array_unique(array_column($topology_prototypes, 'itemid')));

		$rules = self::getRules($itemids, true);

		if (count($rules) != count($itemids)) {
			self::exception(ZBX_API_ERROR_PERMISSIONS, _('No permissions to referred object or it does not exist!'));
		}

		$existing = array_column(DB::select('topology_prototype', [
			'output' => ['itemid'],
			'filter' => ['itemid' => $itemids]
		]), 'itemid');

		foreach ($topology_prototypes as $i => $tp) {
			$rule = $rules[$tp['itemid']];

			if (self::isDiscovered($rule)) {
				self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/'.($i + 1).'/itemid',
					_('a topology prototype of a discovered rule cannot be changed')
				));
			}

			if (!$db_topology_prototypes && in_array($tp['itemid'], $existing)) {
				self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/'.($i + 1).'/itemid',
					_s('discovery rule "%1$s" already has a topology prototype', $rule['name'])
				));
			}
		}
	}

	/**
	 * Kind, source and fields together: the field names are the contract macros of the kind; the source belongs to Neighbors only.
	 */
	private static function checkContent(array $tp, string $path): void {
		$allowed = self::getContractFields((int) $tp['kind']);

		foreach ($tp['fields'] as $i => $field) {
			if (!in_array($field['name'], $allowed, true)) {
				self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', $path.'/fields/'.($i + 1).'/name',
					_s('field "%1$s" is not a contract macro of this kind', $field['name'])
				));
			}
		}

		if ($tp['kind'] != ZBX_TOPOLOGY_TYPE_NEIGHBORS) {
			if ($tp['source'] != self::SOURCE_MACRO || $tp['source_macro'] !== '') {
				self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', $path.'/source',
					_('a source belongs to the kind Neighbors only')
				));
			}
		}
		elseif ($tp['source'] != self::SOURCE_MACRO && $tp['source_macro'] !== '') {
			self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', $path.'/source_macro',
				_('a macro is given only with the source "from a macro"')
			));
		}
	}

	/**
	 * @param array $topology_prototypes
	 *
	 * @throws APIException
	 *
	 * @return array
	 */
	public function update(array $topology_prototypes): array {
		self::validateUpdate($topology_prototypes, $db_topology_prototypes);

		$upd = [];

		foreach ($topology_prototypes as $tp) {
			$db = $db_topology_prototypes[$tp['topology_prototypeid']];
			$values = array_intersect_key($tp, array_flip(['kind', 'source', 'source_macro', 'discover', 'name_template', 'key_template']));

			foreach ($values as $k => $v) {
				if ((string) $v === (string) $db[$k]) {
					unset($values[$k]);
				}
			}

			if ($values) {
				$upd[] = ['values' => $values, 'where' => ['topology_prototypeid' => $tp['topology_prototypeid']]];
			}
		}

		if ($upd) {
			DB::update('topology_prototype', $upd);
		}

		self::updateFields($topology_prototypes, $db_topology_prototypes);

		self::inherit(array_column($topology_prototypes, 'topology_prototypeid'));

		// a changed prototype changes the rows of its rule: the snapshot made from the old mapping must not be read
		$changed = [];

		foreach ($topology_prototypes as $tp) {
			$db = $db_topology_prototypes[$tp['topology_prototypeid']];

			if ($tp['kind'] != $db['kind'] || $tp['source'] != $db['source'] || $tp['source_macro'] !== $db['source_macro']
					|| $tp['fields'] !== $db['fields']) {
				$changed[] = $db['itemid'];
			}
		}

		if ($changed) {
			CTopologyRows::drop($changed);
		}

		self::addAuditLog(CAudit::ACTION_UPDATE, CAudit::RESOURCE_TOPOLOGY_PROTOTYPE, self::auditObjects($topology_prototypes),
			self::auditObjects($db_topology_prototypes)
		);

		return ['topology_prototypeids' => array_column($topology_prototypes, 'topology_prototypeid')];
	}

	/**
	 * @param array      $topology_prototypes
	 * @param array|null $db_topology_prototypes
	 *
	 * @throws APIException
	 */
	private static function validateUpdate(array &$topology_prototypes, ?array &$db_topology_prototypes = null): void {
		$api_input_rules = ['type' => API_OBJECTS, 'flags' => API_NOT_EMPTY | API_ALLOW_UNEXPECTED, 'uniq' => [['topology_prototypeid']], 'fields' => [
			'topology_prototypeid' => ['type' => API_ID, 'flags' => API_REQUIRED]
		]];

		if (!CApiInputValidator::validate($api_input_rules, $topology_prototypes, '/', $error)) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $error);
		}

		$db_topology_prototypes = DB::select('topology_prototype', [
			'output' => self::OUTPUT_FIELDS,
			'filter' => ['topology_prototypeid' => array_column($topology_prototypes, 'topology_prototypeid')],
			'preservekeys' => true
		]);

		if (count($db_topology_prototypes) != count($topology_prototypes)) {
			self::exception(ZBX_API_ERROR_PERMISSIONS, _('No permissions to referred object or it does not exist!'));
		}

		// the stored fields, to compare and to audit
		foreach ($db_topology_prototypes as &$db) {
			$db['fields'] = [];
		}
		unset($db);

		foreach (DB::select('topology_prototype_field', [
			'output' => ['topology_prototype_fieldid', 'topology_prototypeid', 'name', 'value'],
			'filter' => ['topology_prototypeid' => array_keys($db_topology_prototypes)],
			'sortfield' => ['topology_prototype_fieldid']
		]) as $f) {
			// with the id: the audit record names a mapped field by it
			$db_topology_prototypes[$f['topology_prototypeid']]['fields'][] = ['topology_prototype_fieldid' => $f['topology_prototype_fieldid'],
				'name' => $f['name'], 'value' => $f['value']
			];
		}

		self::checkRules(array_map(static fn($tp) => ['itemid' => $db_topology_prototypes[$tp['topology_prototypeid']]['itemid']],
			$topology_prototypes
		), $db_topology_prototypes);

		$api_input_rules = ['type' => API_OBJECTS, 'flags' => API_NOT_EMPTY, 'uniq' => [['topology_prototypeid']], 'fields' => [
			'topology_prototypeid' => ['type' => API_ID, 'flags' => API_REQUIRED],
			'kind' =>			['type' => API_INT32, 'in' => implode(',', self::getKinds())],
			'source' =>			['type' => API_INT32, 'in' => implode(',', [self::SOURCE_MACRO, self::SOURCE_LLDP, self::SOURCE_CDP])],
			'source_macro' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype', 'source_macro')],
			'discover' =>		['type' => API_INT32, 'in' => implode(',', [self::DISCOVER, self::NO_DISCOVER])],
			'name_template' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype', 'name_template')],
			'key_template' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype', 'key_template')],
			'fields' =>			['type' => API_OBJECTS, 'uniq' => [['name']], 'fields' => [
				'name' =>			['type' => API_STRING_UTF8, 'flags' => API_REQUIRED | API_NOT_EMPTY, 'length' => DB::getFieldLength('topology_prototype_field', 'name')],
				'value' =>			['type' => API_STRING_UTF8, 'flags' => API_REQUIRED, 'length' => DB::getFieldLength('topology_prototype_field', 'value')]
			]]
		]];

		if (!CApiInputValidator::validate($api_input_rules, $topology_prototypes, '/', $error)) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $error);
		}

		foreach ($topology_prototypes as $i => &$tp) {
			$db = $db_topology_prototypes[$tp['topology_prototypeid']];

			if (bccomp((string) $db['templateid'], '0') != 0 && array_diff(array_keys($tp), ['topology_prototypeid', 'discover'])) {
				self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/'.($i + 1),
					_('cannot update a prototype inherited from a template, except "discover"')
				));
			}

			$tp += array_intersect_key($db, array_flip(['itemid', 'kind', 'source', 'source_macro', 'discover', 'name_template', 'key_template', 'fields']));
			self::checkContent($tp, '/'.($i + 1));
		}
		unset($tp);
	}

	/**
	 * @param array $topology_prototypeids
	 *
	 * @throws APIException
	 *
	 * @return array
	 */
	public function delete(array $topology_prototypeids): array {
		$api_input_rules = ['type' => API_IDS, 'flags' => API_NOT_EMPTY, 'uniq' => true];

		if (!CApiInputValidator::validate($api_input_rules, $topology_prototypeids, '/', $error)) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $error);
		}

		$db = DB::select('topology_prototype', [
			'output' => self::OUTPUT_FIELDS,
			'filter' => ['topology_prototypeid' => $topology_prototypeids],
			'preservekeys' => true
		]);

		if (count($db) != count($topology_prototypeids)) {
			self::exception(ZBX_API_ERROR_PERMISSIONS, _('No permissions to referred object or it does not exist!'));
		}

		$rules = self::getRules(array_values(array_column($db, 'itemid')), true);

		foreach ($db as $row) {
			if (!array_key_exists($row['itemid'], $rules)) {
				self::exception(ZBX_API_ERROR_PERMISSIONS, _('No permissions to referred object or it does not exist!'));
			}

			if (self::isDiscovered($rules[$row['itemid']])) {
				self::exception(ZBX_API_ERROR_PARAMETERS, _('Cannot delete a topology prototype of a discovered rule.'));
			}

			if (bccomp((string) $row['templateid'], '0') != 0) {
				self::exception(ZBX_API_ERROR_PARAMETERS, _('Cannot delete a topology prototype inherited from a template.'));
			}
		}

		// the prototypes inherited from these ones go with them
		$children = DB::select('topology_prototype', [
			'output' => ['topology_prototypeid', 'itemid'],
			'filter' => ['templateid' => $topology_prototypeids]
		]);
		$all_ids = array_merge($topology_prototypeids, array_column($children, 'topology_prototypeid'));

		DB::delete('topology_prototype_field', ['topology_prototypeid' => $all_ids]);
		DB::delete('topology_prototype', ['topology_prototypeid' => $all_ids]);

		// the rows of the rule are not mapped any more: the snapshot made from the mapping must not stay
		CTopologyRows::drop(array_merge(array_column($db, 'itemid'), array_column($children, 'itemid')));

		self::addAuditLog(CAudit::ACTION_DELETE, CAudit::RESOURCE_TOPOLOGY_PROTOTYPE, self::auditObjects($db));

		return ['topology_prototypeids' => $topology_prototypeids];
	}

	/**
	 * The strings of the kind that the export writes, by the topology type value: every stored value, the reserved kinds too (a
	 * prototype that the DB upgrade made of such a rule), so that a stored value never makes the export fail (LLD spec §2.5). The
	 * import must not use this list: see getKindImportStrings().
	 */
	public static function getKindExportStrings(): array {
		return array_diff_key(CTopologyType::getExportAllStrings(), [ZBX_TOPOLOGY_TYPE_NONE => null]);
	}

	/**
	 * The strings of the kind that the import accepts: the reserved kinds are refused as an unknown value.
	 */
	public static function getKindImportStrings(): array {
		return array_intersect_key(self::getKindExportStrings(), array_flip(self::getKinds()));
	}

	/**
	 * The strings of the source in export/import.
	 */
	public static function getSourceExportStrings(): array {
		return [self::SOURCE_MACRO => 'MACRO', self::SOURCE_LLDP => 'LLDP', self::SOURCE_CDP => 'CDP'];
	}

	/**
	 * Inheritance (task 210 part 4): a prototype of a template rule is copied to the rules that the template's rule is linked to
	 * (items.templateid = the rule), with templateid = the parent prototype and the same content and fields. A child that exists is
	 * updated (kind, source, discover, fields), a child rule without a prototype gets one. The snapshot of a child rule whose mapping
	 * changed is removed (it was made from the old mapping).
	 *
	 * @param array      $topology_prototypeids  the prototypes on template rules (others have no child rules)
	 * @param array|null $hostids                only the child rules of these hosts (linking a template to hosts)
	 */
	private static function inherit(array $topology_prototypeids, ?array $hostids = null): void {
		$parents = DB::select('topology_prototype', [
			'output' => self::OUTPUT_FIELDS,
			'filter' => ['topology_prototypeid' => $topology_prototypeids],
			'preservekeys' => true
		]);

		if (!$parents) {
			return;
		}

		$fields = [];

		foreach (DB::select('topology_prototype_field', [
			'output' => ['topology_prototypeid', 'name', 'value'],
			'filter' => ['topology_prototypeid' => array_keys($parents)],
			'sortfield' => ['topology_prototype_fieldid']
		]) as $f) {
			$fields[$f['topology_prototypeid']][] = ['name' => $f['name'], 'value' => $f['value']];
		}

		$by_rule = [];

		foreach ($parents as $id => $parent) {
			$by_rule[$parent['itemid']] = $id;
		}

		$sql = 'SELECT i.itemid,i.templateid AS parent_itemid FROM items i WHERE '.dbConditionId('i.templateid', array_keys($by_rule));

		if ($hostids !== null) {
			$sql .= ' AND '.dbConditionId('i.hostid', $hostids);
		}

		$children = [];

		foreach (DBfetchArray(DBselect($sql)) as $row) {
			$children[$row['itemid']] = $by_rule[$row['parent_itemid']];
		}

		if (!$children) {
			return;
		}

		$db_children = DB::select('topology_prototype', [
			'output' => self::OUTPUT_FIELDS,
			'filter' => ['itemid' => array_keys($children)],
			'preservekeys' => true
		]);
		$existing = [];

		foreach ($db_children as $id => $child) {
			$existing[$child['itemid']] = $id;
		}

		$db_child_fields = [];

		foreach (DB::select('topology_prototype_field', [
			'output' => ['topology_prototypeid', 'name', 'value'],
			'filter' => ['topology_prototypeid' => array_keys($db_children)],
			'sortfield' => ['topology_prototype_fieldid']
		]) as $f) {
			$db_child_fields[$f['topology_prototypeid']][] = ['name' => $f['name'], 'value' => $f['value']];
		}

		$ins = [];
		$upd_fields = [];
		$snapshots = [];

		foreach ($children as $itemid => $parentid) {
			$parent = $parents[$parentid];
			$values = ['templateid' => $parentid, 'kind' => $parent['kind'], 'source' => $parent['source'],
				'source_macro' => $parent['source_macro'], 'discover' => $parent['discover'],
				'name_template' => $parent['name_template'], 'key_template' => $parent['key_template']
			];

			if (array_key_exists($itemid, $existing)) {
				$child = $db_children[$existing[$itemid]];

				// linked from another template: not touched; an own (unlinked) prototype is taken over, as items are
				if ($child['templateid'] != $parentid && bccomp((string) $child['templateid'], '0') != 0) {
					continue;
				}

				// an inherited prototype keeps its own "discover" when the parent's is unchanged: here the parent's value rules, as for other prototypes at link time
				$changed = false;

				foreach (['kind', 'source', 'source_macro', 'name_template', 'key_template'] as $k) {
					$changed = $changed || (string) $child[$k] !== (string) $parent[$k];
				}

				$fields_changed = ($db_child_fields[$child['topology_prototypeid']] ?? []) !== ($fields[$parentid] ?? []);

				DB::update('topology_prototype', ['values' => $values, 'where' => ['topology_prototypeid' => $child['topology_prototypeid']]]);

				if ($fields_changed) {
					$upd_fields[$child['topology_prototypeid']] = $fields[$parentid] ?? [];
				}

				if ($changed || $fields_changed) {
					$snapshots[] = $itemid;
				}
			}
			else {
				$ins[$itemid] = $values + ['itemid' => $itemid, 'uuid' => ''];
			}
		}

		$new_ids = $ins ? DB::insert('topology_prototype', array_values($ins)) : [];
		$i = 0;

		foreach ($ins as $itemid => $row) {
			$upd_fields[$new_ids[$i++]] = $fields[$row['templateid']] ?? [];
			$snapshots[] = $itemid;
		}

		foreach ($upd_fields as $id => $list) {
			DB::delete('topology_prototype_field', ['topology_prototypeid' => $id]);

			if ($list) {
				DB::insert('topology_prototype_field', array_map(static fn($f) => ['topology_prototypeid' => $id] + $f, $list));
			}
		}

		if ($snapshots) {
			CTopologyRows::drop($snapshots);
		}

		// the children of a template (a template linked to a template) go further
		self::inherit(array_values($new_ids), $hostids);
		self::inherit(array_column($db_children, 'topology_prototypeid'), $hostids);
	}

	/**
	 * Called when templates are linked to hosts: copy the prototypes of the template rules to the child rules.
	 *
	 * @param array $ruleids  the rules of the linked templates
	 * @param array $hostids
	 */
	public static function linkTemplateObjects(array $ruleids, array $hostids): void {
		$ids = array_keys(DB::select('topology_prototype', ['output' => ['topology_prototypeid'], 'filter' => ['itemid' => $ruleids], 'preservekeys' => true]));

		if ($ids) {
			self::inherit($ids, $hostids);
		}
	}

	/**
	 * Called when templates are unlinked without clearing: the prototypes of the rules become the host's own.
	 *
	 * @param array $ruleids  the child rules that were unlinked
	 */
	public static function unlinkTemplateObjects(array $ruleids): void {
		DB::update('topology_prototype', ['values' => ['templateid' => null], 'where' => ['itemid' => $ruleids]]);
	}

	/**
	 * Replace the stored fields of the prototypes by the given ones (the list is small).
	 */
	private static function updateFields(array &$topology_prototypes, array $db_topology_prototypes = []): void {
		$ins = [];
		$del = [];
		$content = static fn(array $fields): array => array_map(static fn($f) => ['name' => $f['name'], 'value' => $f['value']], $fields);

		foreach ($topology_prototypes as $i => &$tp) {
			if (!array_key_exists('fields', $tp)) {
				continue;
			}

			if (array_key_exists($tp['topology_prototypeid'], $db_topology_prototypes)) {
				$db_fields = $db_topology_prototypes[$tp['topology_prototypeid']]['fields'];

				if ($content($db_fields) === $content($tp['fields'])) {
					$tp['fields'] = $db_fields;
					continue;
				}
			}

			$del[] = $tp['topology_prototypeid'];

			foreach ($tp['fields'] as $j => $f) {
				$ins[] = ['topology_prototypeid' => $tp['topology_prototypeid'], 'name' => $f['name'], 'value' => $f['value']];
				$positions[] = [$i, $j];
			}
		}
		unset($tp);

		if ($del) {
			DB::delete('topology_prototype_field', ['topology_prototypeid' => $del]);
		}

		if ($ins) {
			foreach (DB::insert('topology_prototype_field', $ins) as $k => $fieldid) {
				[$i, $j] = $positions[$k];
				$topology_prototypes[$i]['fields'][$j]['topology_prototype_fieldid'] = $fieldid;
			}
		}
	}

	/**
	 * The objects for the audit log: the table fields and a display name (the rule and the kind).
	 */
	private static function auditObjects(array $objects): array {
		$result = [];

		foreach ($objects as $id => $o) {
			$o['name'] = CTopologyType::getLabel((int) $o['kind']).' (rule '.$o['itemid'].')';
			$result[$id] = $o;
		}

		return $result;
	}

	private static function addUuid(array &$topology_prototypes): void {
		$itemids = array_column($topology_prototypes, 'itemid');
		$templates = array_column(DBfetchArray(DBselect(
			'SELECT i.itemid FROM items i,hosts h WHERE i.hostid=h.hostid AND h.status='.HOST_STATUS_TEMPLATE.
				' AND '.dbConditionId('i.itemid', $itemids)
		)), 'itemid');

		foreach ($topology_prototypes as &$tp) {
			if (in_array($tp['itemid'], $templates) && !array_key_exists('uuid', $tp)) {
				$tp['uuid'] = generateUuidV4();
			}
		}
		unset($tp);
	}
}
