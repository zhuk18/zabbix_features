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
 * A prototype maps the rows of its rule to the evidence of its sections (task 223, D121: Device, Port, Neighbor; at least one): for each
 * contract field of a section (CTopologySection) a text with LLD macros or a constant; a field that is not set keeps the contract macro.
 * The model of the API and of the inheritance is the item prototype, the child tables (sections, their fields) are the host prototype's
 * pattern.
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

	public const OUTPUT_FIELDS = ['topology_prototypeid', 'itemid', 'templateid', 'discover', 'uuid', 'description'];

	public const SECTION_FIELDS = ['section', 'source', 'source_macro', 'name_template', 'key_template', 'fields'];

	public const SOURCE_MACRO = 0;
	public const SOURCE_LLDP = 1;
	public const SOURCE_CDP = 2;
	public const SOURCE_MNDP = 3;

	public const DISCOVER = 0;
	public const NO_DISCOVER = 1;

	/**
	 * The sections a prototype can have: Port, Neighbor, Device (model §5.1; 3 Learned MACs and 4 LAG are reserved for release 3).
	 */
	public static function getSections(): array {
		return [ZBX_TOPOLOGY_SECTION_PORT, ZBX_TOPOLOGY_SECTION_NEIGHBOR, ZBX_TOPOLOGY_SECTION_DEVICE];
	}

	/**
	 * The contract fields (LLD macros) of a section that a prototype can map: required, one of, optional.
	 */
	public static function getContractFields(int $section): array {
		$contract = CTopologySection::getContract($section);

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
			'filter' =>					['type' => API_FILTER, 'flags' => API_ALLOW_NULL, 'default' => null, 'fields' => ['topology_prototypeid', 'itemid', 'templateid', 'discover']],
			// output
			'output' =>					['type' => API_OUTPUT, 'in' => implode(',', self::OUTPUT_FIELDS), 'default' => API_OUTPUT_EXTEND],
			'countOutput' =>			['type' => API_FLAG, 'default' => false],
			'selectSections' =>			['type' => API_OUTPUT, 'flags' => API_ALLOW_NULL, 'in' => implode(',', self::SECTION_FIELDS), 'default' => null],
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
				$result = $this->unsetExtraFields($result, ['itemid', 'templateid', 'discover', 'uuid', 'description'], $options['output']);
			}
		}

		return $options['preservekeys'] ? $result : array_values($result);
	}

	protected function addRelatedObjects(array $options, array $result): array {
		$result = parent::addRelatedObjects($options, $result);

		if ($options['selectSections'] !== null) {
			$sections = self::getStoredSections(array_keys($result));
			$output = $options['selectSections'] === API_OUTPUT_EXTEND ? self::SECTION_FIELDS : $options['selectSections'];

			foreach ($result as $id => &$row) {
				$row['sections'] = [];

				foreach ($sections[$id] ?? [] as $section) {
					$section['fields'] = self::fieldValues($section['fields']);
					$row['sections'][] = array_intersect_key($section, array_flip($output));
				}
			}
			unset($row);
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
			$tp['sections'] = self::saveSections($ids[$i], $tp['sections']);
		}
		unset($tp);

		self::inherit($ids);

		self::addAuditLog(CAudit::ACTION_ADD, CAudit::RESOURCE_TOPOLOGY_PROTOTYPE, self::auditObjects($topology_prototypes));

		return ['topology_prototypeids' => $ids];
	}

	/**
	 * The API rules of the `sections` array: each section once, at least one.
	 */
	private static function sectionsRules(): array {
		return ['type' => API_OBJECTS, 'flags' => API_NOT_EMPTY, 'uniq' => [['section']], 'fields' => [
			'section' =>		['type' => API_INT32, 'flags' => API_REQUIRED, 'in' => implode(',', self::getSections())],
			'source' =>			['type' => API_INT32, 'in' => implode(',', [self::SOURCE_MACRO, self::SOURCE_LLDP, self::SOURCE_CDP, self::SOURCE_MNDP]), 'default' => self::SOURCE_MACRO],
			'source_macro' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype_section', 'source_macro'), 'default' => DB::getDefault('topology_prototype_section', 'source_macro')],
			'name_template' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype_section', 'name_template'), 'default' => DB::getDefault('topology_prototype_section', 'name_template')],
			'key_template' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype_section', 'key_template'), 'default' => DB::getDefault('topology_prototype_section', 'key_template')],
			'fields' =>			['type' => API_OBJECTS, 'uniq' => [['name']], 'default' => [], 'fields' => [
				'name' =>			['type' => API_STRING_UTF8, 'flags' => API_REQUIRED | API_NOT_EMPTY, 'length' => DB::getFieldLength('topology_prototype_field', 'name')],
				'value' =>			['type' => API_STRING_UTF8, 'flags' => API_REQUIRED, 'length' => DB::getFieldLength('topology_prototype_field', 'value')]
			]]
		]];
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
			'uuid' =>			['type' => API_UUID],
			'description' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype', 'description'), 'default' => ''],
			'sections' =>		['flags' => API_REQUIRED | API_NOT_EMPTY] + self::sectionsRules()
		]];

		if (!CApiInputValidator::validate($api_input_rules, $topology_prototypes, '/', $error)) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $error);
		}

		self::checkRules($topology_prototypes);

		foreach ($topology_prototypes as $i => &$tp) {
			self::checkContent($tp['sections'], '/'.($i + 1));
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
	 * prototype yet (one per rule, D121).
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
	 * Source and fields of each section: the field names are the contract macros of the section; the source belongs to Neighbors only.
	 */
	private static function checkContent(array &$sections, string $path): void {
		foreach ($sections as $s => &$section) {
			$section_path = $path.'/sections/'.((int) $s + 1);
			$allowed = self::getContractFields((int) $section['section']);

			$never_empty = CTopologySection::getFieldsNeverEmpty((int) $section['section']);

			foreach (array_values($section['fields']) as $i => $field) {
				if (!in_array($field['name'], $allowed, true)) {
					self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', $section_path.'/fields/'.($i + 1).'/name',
						_s('field "%1$s" is not a contract macro of this section', $field['name'])
					));
				}

				// D132: '' is "not used"; the identity of a row needs these fields
				if ($field['value'] === '' && in_array($field['name'], $never_empty, true)) {
					self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', $section_path.'/fields/'.($i + 1).'/value',
						_s('field "%1$s" of the section %2$s cannot be "not used"', $field['name'], CTopologySection::getLabel((int) $section['section']))
					));
				}
			}

			// D132: a field equal to its default macro is not stored
			$section['fields'] = array_values(array_filter($section['fields'],
				static fn(array $f): bool => $f['value'] !== CTopologySection::getDefaultMacro((int) $section['section'], $f['name'])
			));

			if ($section['section'] != ZBX_TOPOLOGY_SECTION_NEIGHBOR) {
				if ($section['source'] != self::SOURCE_MACRO || $section['source_macro'] !== '') {
					self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', $section_path.'/source',
						_('a source belongs to the section Neighbor only')
					));
				}
			}
			elseif ($section['source'] != self::SOURCE_MACRO && $section['source_macro'] !== '') {
				self::exception(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', $section_path.'/source_macro',
					_('a macro is given only with the source "from a macro"')
				));
			}
		}
		unset($section);
	}

	/**
	 * The stored sections of the prototypes with their fields (with the ids), in the order of the section.
	 *
	 * @return array  topology_prototypeid => [section rows with 'fields']
	 */
	private static function getStoredSections(array $topology_prototypeids): array {
		$sections = DB::select('topology_prototype_section', [
			'output' => ['topology_prototype_sectionid', 'topology_prototypeid', 'section', 'source', 'source_macro', 'name_template', 'key_template'],
			'filter' => ['topology_prototypeid' => $topology_prototypeids],
			'sortfield' => ['section'],
			'preservekeys' => true
		]);

		foreach ($sections as &$section) {
			$section['fields'] = [];
		}
		unset($section);

		foreach (DB::select('topology_prototype_field', [
			'output' => ['topology_prototype_fieldid', 'topology_prototype_sectionid', 'name', 'value'],
			'filter' => ['topology_prototype_sectionid' => array_keys($sections)],
			'sortfield' => ['topology_prototype_fieldid']
		]) as $f) {
			$sections[$f['topology_prototype_sectionid']]['fields'][] = ['topology_prototype_fieldid' => $f['topology_prototype_fieldid'],
				'name' => $f['name'], 'value' => $f['value']
			];
		}

		$result = [];

		foreach ($sections as $section) {
			$topology_prototypeid = $section['topology_prototypeid'];
			unset($section['topology_prototypeid']);
			$result[$topology_prototypeid][] = $section;
		}

		return $result;
	}

	private static function fieldValues(array $fields): array {
		return array_map(static fn($f) => ['name' => $f['name'], 'value' => $f['value']], array_values($fields));
	}

	/**
	 * The content of sections that makes the rows of the rule (LLD spec §3.6): a change of it deletes them; the name template does not.
	 */
	private static function mappingOf(array $sections): array {
		$result = [];

		foreach ($sections as $section) {
			$fields = self::fieldValues($section['fields']);
			usort($fields, static fn($a, $b) => strcmp($a['name'], $b['name']));
			$result[(int) $section['section']] = [(int) $section['source'], (string) $section['source_macro'], (string) $section['key_template'], $fields];
		}

		ksort($result);

		return $result;
	}

	/**
	 * Store the sections of one prototype in place of the stored ones. A section that stays keeps its id and a field that stays keeps its id (the audit record names them by it).
	 *
	 * @param string $topology_prototypeid
	 * @param array  $sections
	 * @param array  $db_sections  as getStoredSections() gives them
	 *
	 * @return array  the sections with their ids
	 */
	private static function saveSections(string $topology_prototypeid, array $sections, array $db_sections = []): array {
		$db_sections = array_column($db_sections, null, 'section');
		$del_fields = [];
		$result = [];

		foreach ($sections as $section) {
			$db = $db_sections[$section['section']] ?? null;
			unset($db_sections[$section['section']]);

			$values = array_intersect_key($section, array_flip(['section', 'source', 'source_macro', 'name_template', 'key_template']));

			if ($db === null) {
				[$sectionid] = DB::insert('topology_prototype_section', [['topology_prototypeid' => $topology_prototypeid] + $values]);
				$db = ['fields' => []];
			}
			else {
				$sectionid = $db['topology_prototype_sectionid'];
				$upd = array_filter($values, static fn($v, $k) => (string) $v !== (string) $db[$k], ARRAY_FILTER_USE_BOTH);

				if ($upd) {
					DB::update('topology_prototype_section', ['values' => $upd, 'where' => ['topology_prototype_sectionid' => $sectionid]]);
				}
			}

			$db_fields = array_column($db['fields'], null, 'name');
			$fields = [];
			$ins = [];

			foreach (array_values($section['fields']) as $i => $field) {
				$fields[$i] = ['name' => $field['name'], 'value' => $field['value']];

				if (!array_key_exists($field['name'], $db_fields)) {
					$ins[$i] = ['topology_prototype_sectionid' => $sectionid] + $fields[$i];
					continue;
				}

				$db_field = $db_fields[$field['name']];
				unset($db_fields[$field['name']]);
				$fields[$i]['topology_prototype_fieldid'] = $db_field['topology_prototype_fieldid'];

				if ($db_field['value'] !== $field['value']) {
					DB::update('topology_prototype_field', ['values' => ['value' => $field['value']],
						'where' => ['topology_prototype_fieldid' => $db_field['topology_prototype_fieldid']]
					]);
				}
			}

			if ($ins) {
				foreach (array_combine(array_keys($ins), DB::insert('topology_prototype_field', array_values($ins))) as $i => $fieldid) {
					$fields[$i]['topology_prototype_fieldid'] = $fieldid;
				}
			}

			$del_fields = array_merge($del_fields, array_column($db_fields, 'topology_prototype_fieldid'));
			$result[] = ['topology_prototype_sectionid' => $sectionid] + $values + ['fields' => $fields];
		}

		foreach ($db_sections as $db) {
			$del_fields = array_merge($del_fields, array_column($db['fields'], 'topology_prototype_fieldid'));
		}

		if ($del_fields) {
			DB::delete('topology_prototype_field', ['topology_prototype_fieldid' => $del_fields]);
		}

		if ($db_sections) {
			DB::delete('topology_prototype_section', ['topology_prototype_sectionid' => array_column($db_sections, 'topology_prototype_sectionid')]);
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
	public function update(array $topology_prototypes): array {
		self::validateUpdate($topology_prototypes, $db_topology_prototypes);

		$upd = [];
		$changed = [];

		foreach ($topology_prototypes as &$tp) {
			$db = $db_topology_prototypes[$tp['topology_prototypeid']];

			$values = [];

			foreach (['discover', 'description'] as $field) {
				if ((string) $tp[$field] !== (string) $db[$field]) {
					$values[$field] = $tp[$field];
				}
			}

			if ($values) {
				$upd[] = ['values' => $values, 'where' => ['topology_prototypeid' => $tp['topology_prototypeid']]];
			}

			// a changed section changes the rows of its rule: the snapshot made from the old mapping must not be read
			if (self::mappingOf($tp['sections']) !== self::mappingOf($db['sections'])) {
				$changed[] = $db['itemid'];
			}

			$tp['sections'] = self::saveSections($tp['topology_prototypeid'], $tp['sections'], $db['sections']);
		}
		unset($tp);

		if ($upd) {
			DB::update('topology_prototype', $upd);
		}

		self::inherit(array_column($topology_prototypes, 'topology_prototypeid'));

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

		$sections = self::getStoredSections(array_keys($db_topology_prototypes));

		foreach ($db_topology_prototypes as $id => &$db) {
			$db['sections'] = $sections[$id] ?? [];
		}
		unset($db);

		self::checkRules(array_map(static fn($tp) => ['itemid' => $db_topology_prototypes[$tp['topology_prototypeid']]['itemid']],
			$topology_prototypes
		), $db_topology_prototypes);

		$api_input_rules = ['type' => API_OBJECTS, 'flags' => API_NOT_EMPTY, 'uniq' => [['topology_prototypeid']], 'fields' => [
			'topology_prototypeid' => ['type' => API_ID, 'flags' => API_REQUIRED],
			'discover' =>		['type' => API_INT32, 'in' => implode(',', [self::DISCOVER, self::NO_DISCOVER])],
			'description' =>	['type' => API_STRING_UTF8, 'length' => DB::getFieldLength('topology_prototype', 'description')],
			'sections' =>		self::sectionsRules()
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

			$tp += array_intersect_key($db, array_flip(['itemid', 'discover', 'description', 'sections']));
			self::checkContent($tp['sections'], '/'.($i + 1));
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

		$audit = self::auditObjects($db);

		foreach (self::getStoredSections($all_ids) as $topology_prototypeid => $sections) {
			self::saveSections((string) $topology_prototypeid, [], $sections);
		}

		DB::delete('topology_prototype', ['topology_prototypeid' => $all_ids]);

		// the rows of the rule are not mapped any more: the snapshot made from the mapping must not stay
		CTopologyRows::drop(array_merge(array_column($db, 'itemid'), array_column($children, 'itemid')));

		self::addAuditLog(CAudit::ACTION_DELETE, CAudit::RESOURCE_TOPOLOGY_PROTOTYPE, $audit);

		return ['topology_prototypeids' => $topology_prototypeids];
	}

	/**
	 * The strings of a section in export/import (LLD spec §2.5), by the section value: also the reserved ones, so that a stored value never makes the export fail.
	 */
	public static function getSectionExportStrings(): array {
		return [ZBX_TOPOLOGY_SECTION_PORT => 'PORT', ZBX_TOPOLOGY_SECTION_NEIGHBOR => 'NEIGHBOR', ZBX_TOPOLOGY_SECTION_LEARNED_MACS => 'LEARNED_MACS',
			ZBX_TOPOLOGY_SECTION_LAG => 'LAG', ZBX_TOPOLOGY_SECTION_DEVICE => 'DEVICE'
		];
	}

	/**
	 * The strings of a section that the import accepts: the reserved ones are refused as an unknown value.
	 */
	public static function getSectionImportStrings(): array {
		return array_intersect_key(self::getSectionExportStrings(), array_flip(self::getSections()));
	}

	/**
	 * The strings of `type` of a prototype of an older file (task 210, the strings of the topology types), and those that the import accepts.
	 */
	public static function getKindExportStrings(): array {
		return array_diff_key(CTopologySection::getExportAllStrings(), [ZBX_TOPOLOGY_SECTION_NONE => null]);
	}

	public static function getKindImportStrings(): array {
		return array_intersect_key(self::getKindExportStrings(), array_flip(self::getSections()));
	}

	/**
	 * The strings of the source in export/import.
	 */
	public static function getSourceExportStrings(): array {
		return [self::SOURCE_MACRO => 'MACRO', self::SOURCE_LLDP => 'LLDP', self::SOURCE_CDP => 'CDP', self::SOURCE_MNDP => 'MNDP'];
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

		$sections = self::getStoredSections(array_keys($parents));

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

		$db_child_sections = self::getStoredSections(array_keys($db_children));
		$ins = [];
		$upd_sections = [];
		$snapshots = [];

		foreach ($children as $itemid => $parentid) {
			$parent = $parents[$parentid];
			$values = ['templateid' => $parentid, 'discover' => $parent['discover'], 'description' => $parent['description']];

			if (array_key_exists($itemid, $existing)) {
				$child = $db_children[$existing[$itemid]];

				// linked from another template: not touched; an own (unlinked) prototype is taken over, as items are
				if ($child['templateid'] != $parentid && bccomp((string) $child['templateid'], '0') != 0) {
					continue;
				}

				DB::update('topology_prototype', ['values' => $values, 'where' => ['topology_prototypeid' => $child['topology_prototypeid']]]);

				$upd_sections[$child['topology_prototypeid']] = $parentid;

				if (self::mappingOf($db_child_sections[$child['topology_prototypeid']] ?? []) !== self::mappingOf($sections[$parentid] ?? [])) {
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
			$upd_sections[$new_ids[$i++]] = $row['templateid'];
			$snapshots[] = $itemid;
		}

		foreach ($upd_sections as $id => $parentid) {
			self::saveSections((string) $id, $sections[$parentid] ?? [], $db_child_sections[$id] ?? []);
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
	 * The objects for the audit log: the table fields and a display name (the sections and the rule).
	 */
	private static function auditObjects(array $objects): array {
		$result = [];

		foreach ($objects as $id => $o) {
			$sections = $o['sections'] ?? self::getStoredSections([$o['topology_prototypeid']])[$o['topology_prototypeid']] ?? [];
			$o['name'] = implode(', ', array_map(static fn($s) => CTopologySection::getLabel((int) $s['section']), $sections)).' (rule '.$o['itemid'].')';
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
