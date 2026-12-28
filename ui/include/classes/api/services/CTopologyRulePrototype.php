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
 * Topology prototypes (task 250, D209): at most one per discovery rule or discovery rule prototype. A rule with one is a topology
 * rule: the prototype takes the device and port rows, and with "neighbors" the neighbor rows. The one of a discovered rule is made by LLD
 * from its rule prototype: read-only. The model of the API and of the inheritance is the item prototype.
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
	protected $sortColumns = ['topology_prototypeid', 'itemid'];

	public const OUTPUT_FIELDS = ['topology_prototypeid', 'itemid', 'templateid', 'discover', 'neighbors', 'uuid', 'description'];

	public const NEIGHBORS_OFF = 0;
	public const NEIGHBORS_ON = 1;

	public const DISCOVER = 0;
	public const NO_DISCOVER = 1;

	/**
	 * What the prototype takes from its rule, for lists.
	 */
	public static function getNeighborsLabel(int $neighbors): string {
		return $neighbors == self::NEIGHBORS_ON ? _('Device, neighbors') : _('Device');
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
			'filter' =>					['type' => API_FILTER, 'flags' => API_ALLOW_NULL, 'default' => null, 'fields' => ['topology_prototypeid', 'itemid', 'templateid', 'discover', 'neighbors']],
			// output
			'output' =>					['type' => API_OUTPUT, 'in' => implode(',', self::OUTPUT_FIELDS), 'default' => API_OUTPUT_EXTEND],
			'countOutput' =>			['type' => API_FLAG, 'default' => false],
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

		$result = DBfetchArray(DBselect(
			'SELECT tp.topology_prototypeid,tp.itemid,tp.templateid,tp.discover,tp.neighbors,tp.uuid,tp.description FROM '.$from.
				($where ? ' WHERE '.implode(' AND ', $where) : '')
		));
		$result = array_column($result, null, 'topology_prototypeid');

		if ($result) {
			// the rights of the discovery rule: readable (or editable) rule, or the prototype is not given
			$rules = self::getRules(array_values(array_unique(array_column($result, 'itemid'))), $options['editable']);
			$result = array_filter($result, static fn(array $row): bool => array_key_exists($row['itemid'], $rules));
		}

		if ($options['countOutput']) {
			return (string) count($result);
		}

		if ($options['sortfield']) {
			$sort = [];

			foreach ($options['sortfield'] as $i => $field) {
				$sort[] = ['field' => $field, 'order' => is_array($options['sortorder'])
					? ($options['sortorder'][$i] ?? ZBX_SORT_UP) : ($options['sortorder'] ?: ZBX_SORT_UP)];
			}

			CArrayHelper::sort($result, $sort);
		}

		// after the rights: a limit in the query would give a user fewer objects than they may read
		if ($options['limit'] !== null) {
			$result = array_slice($result, 0, $options['limit'], true);
		}

		if ($result) {
			$result = $this->addRelatedObjects($options, $result);

			if ($options['output'] !== API_OUTPUT_EXTEND) {
				$result = $this->unsetExtraFields($result, ['itemid', 'templateid', 'discover', 'neighbors', 'uuid', 'description'], $options['output']);
			}
		}

		return $options['preservekeys'] ? $result : array_values($result);
	}

	protected function addRelatedObjects(array $options, array $result): array {
		$result = parent::addRelatedObjects($options, $result);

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

		self::inherit($ids);
		CTopologyRunRow::requestData();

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
			'discover' =>		['type' => API_INT32, 'in' => implode(',', [self::DISCOVER, self::NO_DISCOVER]), 'default' => self::DISCOVER],
			'neighbors' =>			['type' => API_INT32, 'in' => implode(',', [self::NEIGHBORS_OFF, self::NEIGHBORS_ON]), 'default' => self::NEIGHBORS_ON],
			'uuid' =>			['type' => API_UUID],
			'description' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype', 'description'), 'default' => '']
		]];

		if (!CApiInputValidator::validate($api_input_rules, $topology_prototypes, '/', $error)) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $error);
		}

		$itemids = array_values(array_unique(array_column($topology_prototypes, 'itemid')));
		$rules = self::getRules($itemids, true);

		if (count($rules) != count($itemids)) {
			self::exception(ZBX_API_ERROR_PERMISSIONS, _('No permissions to referred object or it does not exist!'));
		}

		$existing = [];

		foreach (DB::select('topology_prototype', ['output' => ['itemid'], 'filter' => ['itemid' => $itemids]]) as $row) {
			$existing[$row['itemid']] = true;
		}

		foreach ($topology_prototypes as $i => &$tp) {
			$rule = $rules[$tp['itemid']];

			if (self::isDiscovered($rule)) {
				self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/'.($i + 1).'/itemid',
					_('a topology prototype of a discovered rule cannot be changed')
				));
			}

			if (isset($existing[$tp['itemid']])) {
				self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/'.($i + 1).'/itemid',
					_s('discovery rule "%1$s" already has a topology prototype', $rule['name'])
				));
			}

			$tp['templateid'] = null;
		}
		unset($tp);

		self::addUuid($topology_prototypes);
	}

	/**
	 * The discovery rules and discovery rule prototypes of the given ids that the user can read (or edit): itemid => itemid, name,
	 * flags. The rights are those of the host or template.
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
	 * Is the rule one that LLD made (a discovered rule or a discovered rule prototype)? Its topology prototypes follow the ones of
	 * its rule prototype and are not changed by a user.
	 */
	private static function isDiscovered(array $rule): bool {
		return ($rule['flags'] & ZBX_FLAG_DISCOVERY_CREATED) != 0;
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
		$changed = [];	// the changed fields => the ids of the prototypes that changed exactly these

		foreach ($topology_prototypes as $tp) {
			$db = $db_topology_prototypes[$tp['topology_prototypeid']];
			$values = [];

			foreach (['discover', 'neighbors', 'description'] as $field) {
				if ((string) $tp[$field] !== (string) $db[$field]) {
					$values[$field] = $tp[$field];
				}
			}

			if ($values) {
				$upd[] = ['values' => $values, 'where' => ['topology_prototypeid' => $tp['topology_prototypeid']]];
				$changed[implode(',', array_keys($values))][] = $tp['topology_prototypeid'];
			}
		}

		if ($upd) {
			DB::update('topology_prototype', $upd);
			foreach ($changed as $fields => $ids) {
				self::inherit($ids, null, explode(',', $fields));
			}

			CTopologyRunRow::requestData();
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
		$api_input_rules = ['type' => API_OBJECTS, 'flags' => API_NOT_EMPTY, 'uniq' => [['topology_prototypeid']], 'fields' => [
			'topology_prototypeid' => ['type' => API_ID, 'flags' => API_REQUIRED],
			'discover' =>		['type' => API_INT32, 'in' => implode(',', [self::DISCOVER, self::NO_DISCOVER])],
			'neighbors' =>			['type' => API_INT32, 'in' => implode(',', [self::NEIGHBORS_OFF, self::NEIGHBORS_ON])],
			'description' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype', 'description')]
		]];

		if (!CApiInputValidator::validate($api_input_rules, $topology_prototypes, '/', $error)) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $error);
		}

		$db_topology_prototypes = DB::select('topology_prototype', [
			'output' => self::OUTPUT_FIELDS,
			'filter' => ['topology_prototypeid' => array_column($topology_prototypes, 'topology_prototypeid')],
			'preservekeys' => true
		]);

		$itemids = array_values(array_unique(array_column($db_topology_prototypes, 'itemid')));
		$rules = self::getRules($itemids, true);

		if (count($db_topology_prototypes) != count($topology_prototypes) || count($rules) != count($itemids)) {
			self::exception(ZBX_API_ERROR_PERMISSIONS, _('No permissions to referred object or it does not exist!'));
		}

		foreach ($topology_prototypes as $i => &$tp) {
			$db = $db_topology_prototypes[$tp['topology_prototypeid']];

			if (self::isDiscovered($rules[$db['itemid']])) {
				self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/'.($i + 1),
					_('a topology prototype of a discovered rule cannot be changed')
				));
			}

			if (bccomp((string) $db['templateid'], '0') != 0 && array_key_exists('description', $tp)
					&& $tp['description'] !== $db['description']) {
				self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/'.($i + 1),
					_('cannot update a prototype inherited from a template, except "discover" and "neighbors"')
				));
			}

			$tp += array_intersect_key($db, array_flip(['itemid', 'discover', 'neighbors', 'description']));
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

		$rules = self::getRules(array_values(array_unique(array_column($db, 'itemid'))), true);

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

		// the prototypes inherited from these ones go with them, level by level
		$all_ids = $topology_prototypeids;

		for ($ids = $topology_prototypeids; $ids;) {
			$ids = array_column(DB::select('topology_prototype', [
				'output' => ['topology_prototypeid'],
				'filter' => ['templateid' => $ids]
			]), 'topology_prototypeid');
			$all_ids = array_merge($all_ids, $ids);
		}

		$audit = self::auditObjects($db);

		// the rows of the rules are not touched: the next value of a rule makes them lost
		DB::delete('topology_prototype', ['topology_prototypeid' => array_reverse($all_ids)]);
		CTopologyRunRow::requestData();

		self::addAuditLog(CAudit::ACTION_DELETE, CAudit::RESOURCE_TOPOLOGY_PROTOTYPE, $audit);

		return ['topology_prototypeids' => $topology_prototypeids];
	}

	/**
	 * Inheritance: a prototype of a template rule is copied to the rules that the template's rule is linked to (items.templateid = the
	 * rule), with templateid = the parent prototype. A child rule with its own prototype gets it taken over, as items are;
	 * one that is linked from another template is not touched.
	 *
	 * @param array      $topology_prototypeids  the prototypes on template rules (others have no child rules)
	 * @param array|null $hostids                only the child rules of these hosts (linking a template to hosts)
	 * @param array|null $fields                 after an update: the fields that it changed, the only ones written to the inherited
	 *                                           prototypes of every level; null: all the values (a new prototype, linking)
	 */
	private static function inherit(array $topology_prototypeids, ?array $hostids = null, ?array $fields = null): void {
		$parents = DB::select('topology_prototype', [
			'output' => self::OUTPUT_FIELDS,
			'filter' => ['topology_prototypeid' => $topology_prototypeids],
			'preservekeys' => true
		]);

		if (!$parents) {
			return;
		}

		$by_rule = [];

		foreach ($parents as $id => $parent) {
			$by_rule[$parent['itemid']][$id] = $parent;
		}

		$sql = 'SELECT i.itemid,i.templateid AS parent_itemid FROM items i WHERE '.dbConditionId('i.templateid', array_keys($by_rule));

		if ($hostids !== null) {
			$sql .= ' AND '.dbConditionId('i.hostid', $hostids);
		}

		$children = DBfetchArray(DBselect($sql));

		if (!$children) {
			return;
		}

		$existing = [];

		foreach (DB::select('topology_prototype', [
			'output' => self::OUTPUT_FIELDS,
			'filter' => ['itemid' => array_column($children, 'itemid')]
		]) as $child) {
			$existing[$child['itemid']] = $child;
		}

		$ins = [];
		$next = [];		// taken over: all the values go further down
		$updated = [];	// already inherited from the parent

		foreach ($children as $row) {
			foreach ($by_rule[$row['parent_itemid']] as $parentid => $parent) {
				$values = ['templateid' => $parentid, 'discover' => $parent['discover'], 'neighbors' => $parent['neighbors'],
					'description' => $parent['description']
				];
				$child = $existing[$row['itemid']] ?? null;

				if ($child === null) {
					$ins[] = $values + ['itemid' => $row['itemid'], 'uuid' => ''];
					continue;
				}

				if ($child['templateid'] != $parentid && bccomp((string) $child['templateid'], '0') != 0) {
					continue;
				}

				if ($fields !== null && $child['templateid'] == $parentid) {
					$values = array_intersect_key($values, array_flip($fields));
					$updated[] = $child['topology_prototypeid'];
				}
				else {
					$next[] = $child['topology_prototypeid'];
				}

				DB::update('topology_prototype', ['values' => $values, 'where' => ['topology_prototypeid' => $child['topology_prototypeid']]]);
			}
		}

		if ($ins) {
			$next = array_merge($next, DB::insert('topology_prototype', $ins));
		}

		// a template linked to a template: further down
		self::inherit($next, $hostids);

		if ($updated) {
			self::inherit($updated, $hostids, $fields);
		}
	}

	/**
	 * Called when templates are linked to hosts: copy the prototypes of the template rules to the child rules.
	 *
	 * @param array $ruleids  the rules of the linked templates
	 * @param array $hostids
	 */
	public static function linkTemplateObjects(array $ruleids, array $hostids): void {
		$ids = array_column(DB::select('topology_prototype', ['output' => ['topology_prototypeid'], 'filter' => ['itemid' => $ruleids]]),
			'topology_prototypeid'
		);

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
	 * The objects for the audit log: the table fields and a display name (the rule).
	 */
	private static function auditObjects(array $objects): array {
		$result = [];

		foreach ($objects as $id => $o) {
			$o['name'] = 'Topology prototype (rule '.$o['itemid'].')';
			$result[$id] = $o;
		}

		return $result;
	}

	private static function addUuid(array &$topology_prototypes): void {
		$templates = array_column(DBfetchArray(DBselect(
			'SELECT i.itemid FROM items i,hosts h WHERE i.hostid=h.hostid AND h.status='.HOST_STATUS_TEMPLATE.
				' AND '.dbConditionId('i.itemid', array_column($topology_prototypes, 'itemid'))
		)), 'itemid');

		foreach ($topology_prototypes as &$tp) {
			if (in_array($tp['itemid'], $templates) && !array_key_exists('uuid', $tp)) {
				$tp['uuid'] = generateUuidV4();
			}
		}
		unset($tp);
	}
}
