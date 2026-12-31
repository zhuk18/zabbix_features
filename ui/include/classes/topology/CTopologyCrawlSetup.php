<?php declare(strict_types = 0);
/*
** Zabbix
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
 * "Discover network" (UI spec §12.12, D250, D251): an ordinary network discovery rule with an IP range, and its action, made through the API. Nothing of the topology is in them. An error of any
 * call undoes the calls before it.
 *
 * The rule has two SNMP checks: sysName (unique, the name of a new host) and sysDescr, which the base action does not use: the user adds discovery actions with the condition "Received value
 * contains ..." to link templates by vendor. The names are "Topology: discover <IP range>" (rule and action), by a proxy "Topology: discover <IP range> by <proxy>" (D254): two sites can have the
 * same network. "Discover" again for the same IP range and the same server or proxy changes only the
 * credentials of these two checks (and adds one that is missing), enables the rule and the action, and adds the host group and the template to the action when they are not there. It removes and
 * replaces nothing of the user.
 *
 * hostValues() gives what the dialog starts with when it is opened from a host.
 */
class CTopologyCrawlSetup {

	public const NAME_PREFIX = 'Topology: discover ';
	public const TEMPLATE_NAME = 'Topology by SNMP';
	public const SNMP_KEY = '1.3.6.1.2.1.1.5.0';
	public const SNMP_DESCR_KEY = '1.3.6.1.2.1.1.1.0';

	/** The calls that undo what was done, last first */
	private array $undo = [];

	/**
	 * The button is shown to a user who may create discovery rules, discovery actions and hosts (in at least one host group) and has Manage topology. A Super admin may all of it.
	 */
	public static function mayDiscover(): bool {
		if (CWebUser::isGuest()) {
			return false;
		}

		if (CWebUser::getType() != USER_TYPE_SUPER_ADMIN) {
			if (CWebUser::getType() < USER_TYPE_ZABBIX_ADMIN || !CWebUser::checkAccess(CRoleHelper::ACTIONS_MANAGE_TOPOLOGY)
					|| !CWebUser::checkAccess(CRoleHelper::UI_CONFIGURATION_DISCOVERY)
					|| !CWebUser::checkAccess(CRoleHelper::UI_CONFIGURATION_DISCOVERY_ACTIONS)
					|| !CWebUser::checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS)) {
				return false;
			}
		}

		return (bool) API::HostGroup()->get(['output' => [], 'editable' => true, 'limit' => 1]);
	}

	/** The main SNMP interface of the host when it has an IPv4 address, or null: what the host menu needs to offer "Discover network". */
	public static function hostInterface(string $hostid): ?array {
		$interfaces = API::HostInterface()->get(['output' => ['ip', 'details'], 'hostids' => [$hostid], 'filter' => ['type' => INTERFACE_TYPE_SNMP, 'main' => INTERFACE_PRIMARY]]);

		return $interfaces && filter_var($interfaces[0]['ip'], FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) !== false ? $interfaces[0] : null;
	}

	/**
	 * The values of the dialog for a host (D251), read through the API of the user. A value with a user macro stays only when every macro of it is global and is not defined on the host or its
	 * templates, as a discovery rule resolves global macros only; else the field is empty and is named in "macro_fields". The value of a macro is never read.
	 *
	 * @throws Exception  the user cannot read the host, or it has no SNMP interface with an IPv4 address
	 */
	public static function hostValues(string $hostid): array {
		$hosts = API::Host()->get(['output' => ['hostid', 'monitored_by', 'proxyid'], 'selectParentTemplates' => ['templateid'], 'hostids' => [$hostid]]);
		$interface = $hosts ? self::hostInterface($hostid) : null;

		if ($interface === null) {
			throw new Exception($hosts ? _('The host has no SNMP interface with an IPv4 address.') : _('No permissions to referred object or it does not exist!'));
		}

		$host = $hosts[0];
		$values = [
			'discovery_by' => $host['monitored_by'] == ZBX_MONITORED_BY_SERVER ? ZBX_DISCOVERY_BY_SERVER : ZBX_DISCOVERY_BY_PROXY,
			// a host of a proxy group: a rule takes one proxy, so none is chosen
			'proxyid' => $host['monitored_by'] == ZBX_MONITORED_BY_PROXY ? $host['proxyid'] : '0',
			'iprange' => preg_replace('/\d+$/', '0/24', $interface['ip']),
			'groupid' => '',
			'macro_fields' => []
		];

		$details = $interface['details'];
		$fields = ['snmp_version' => 'version', 'snmp_community' => 'community', 'snmp_contextname' => 'contextname', 'snmp_securityname' => 'securityname',
			'snmp_securitylevel' => 'securitylevel', 'snmp_authprotocol' => 'authprotocol', 'snmp_authpassphrase' => 'authpassphrase', 'snmp_privprotocol' => 'privprotocol',
			'snmp_privpassphrase' => 'privpassphrase'
		];
		$local = null;

		foreach ($fields as $field => $key) {
			if (!array_key_exists($key, $details)) {
				continue;
			}

			$value = (string) $details[$key];

			if (preg_match_all('/\{\$([A-Z0-9_.]+)/', $value, $matches)) {
				$local ??= self::localMacroNames($hostid, array_column($host['parentTemplates'], 'templateid'));
				$global = self::globalMacroNames();

				foreach ($matches[1] as $name) {
					if (array_key_exists($name, $local) || !array_key_exists($name, $global)) {
						$values['macro_fields'][] = $field;
						$value = '';
						break;
					}
				}
			}

			$values[$field] = $value;
		}

		$groups = API::HostGroup()->get(['output' => ['groupid', 'name'], 'hostids' => [$hostid], 'editable' => true]);

		if ($groups) {
			CArrayHelper::sort($groups, ['name']);
			$values['groupid'] = reset($groups)['groupid'];
		}

		return $values;
	}

	/** The name of a user macro without its context, for each macro text */
	private static function macroNames(array $macros): array {
		$names = [];

		foreach ($macros as $macro) {
			if (preg_match('/^\{\$([A-Z0-9_.]+)/', $macro['macro'], $match)) {
				$names[$match[1]] = true;
			}
		}

		return $names;
	}

	/** The names of the macros of the host and of every template above it; names only */
	private static function localMacroNames(string $hostid, array $templateids): array {
		$ids = [$hostid => true];

		while ($templateids) {
			$ids += array_fill_keys($templateids, true);
			$templates = API::Template()->get(['output' => [], 'selectParentTemplates' => ['templateid'], 'templateids' => $templateids, 'nopermissions' => true]);
			$templateids = [];

			foreach ($templates as $template) {
				foreach ($template['parentTemplates'] as $parent) {
					if (!array_key_exists($parent['templateid'], $ids)) {
						$templateids[] = $parent['templateid'];
					}
				}
			}
		}

		return self::macroNames(API::UserMacro()->get(['output' => ['macro'], 'hostids' => array_keys($ids), 'nopermissions' => true]));
	}

	private static function globalMacroNames(): array {
		return self::macroNames(API::UserMacro()->get(['output' => ['macro'], 'globalmacro' => true, 'nopermissions' => true]));
	}

	/** The result of a call of the API: a refusal is an exception with the text of the API. */
	private static function api($result) {
		if ($result === false) {
			throw new Exception(implode(' ', array_column(get_and_clear_messages(), 'message')) ?: _('The call failed.'));
		}

		return $result;
	}

	/** The details of an SNMP interface from the credential fields of the dialog */
	private static function snmpFromInput(array $input): array {
		$version = (int) ($input['snmp_version'] ?? SNMP_V2C);
		$snmp = ['version' => (string) $version];

		if ($version == SNMP_V3) {
			foreach (['securityname', 'securitylevel', 'authprotocol', 'authpassphrase', 'privprotocol', 'privpassphrase', 'contextname'] as $key) {
				if (array_key_exists('snmp_'.$key, $input)) {
					$snmp[$key] = (string) $input['snmp_'.$key];
				}
			}
		}
		else {
			$snmp['community'] = (string) ($input['snmp_community'] ?? '');
		}

		return $snmp;
	}

	/**
	 * The SNMP credentials of a check, from the details of an interface (host.create takes the same array). Every field is given, so a change of the version leaves nothing of the old one.
	 */
	private static function credentials(array $details): array {
		$version = (int) $details['version'];
		$v3 = $version == SNMP_V3;

		return [
			'type' => (string) ($version == SNMP_V1 ? SVC_SNMPv1 : ($v3 ? SVC_SNMPv3 : SVC_SNMPv2c)),
			'snmp_community' => $v3 ? '' : (string) ($details['community'] ?? 'public'),
			'snmpv3_securityname' => $v3 ? (string) ($details['securityname'] ?? '') : '',
			'snmpv3_securitylevel' => (string) ($v3 ? ($details['securitylevel'] ?? ITEM_SNMPV3_SECURITYLEVEL_NOAUTHNOPRIV) : ITEM_SNMPV3_SECURITYLEVEL_NOAUTHNOPRIV),
			'snmpv3_authprotocol' => (string) ($v3 ? ($details['authprotocol'] ?? ITEM_SNMPV3_AUTHPROTOCOL_MD5) : ITEM_SNMPV3_AUTHPROTOCOL_MD5),
			'snmpv3_authpassphrase' => $v3 ? (string) ($details['authpassphrase'] ?? '') : '',
			'snmpv3_privprotocol' => (string) ($v3 ? ($details['privprotocol'] ?? ITEM_SNMPV3_PRIVPROTOCOL_DES) : ITEM_SNMPV3_PRIVPROTOCOL_DES),
			'snmpv3_privpassphrase' => $v3 ? (string) ($details['privpassphrase'] ?? '') : '',
			'snmpv3_contextname' => $v3 ? (string) ($details['contextname'] ?? '') : ''
		];
	}

	/**
	 * The checks of the rule with the credentials of the details of an interface: the checks that are there stay (with their dcheckid, so their discovered services stay), the two of this dialog get
	 * the credentials, and one of them that is missing is added. A rule has one unique check and one check that names the host: sysName takes these roles when no check of the user has them.
	 *
	 * @param array $dchecks  the checks of the existing rule, [] for a new one
	 */
	private static function dchecks(array $details, array $dchecks): array {
		$credentials = self::credentials($details);
		$found = [];

		foreach ($dchecks as &$check) {
			unset($check['druleid']);

			if (in_array($check['type'], [SVC_SNMPv1, SVC_SNMPv2c, SVC_SNMPv3])
					&& in_array($check['key_'], [self::SNMP_KEY, self::SNMP_DESCR_KEY]) && !array_key_exists($check['key_'], $found)) {
				$check = $credentials + $check;
				$found[$check['key_']] = true;
			}
		}
		unset($check);

		if (!array_key_exists(self::SNMP_KEY, $found)) {
			$check = $credentials + ['key_' => self::SNMP_KEY, 'ports' => '161'];

			if (!in_array('1', array_column($dchecks, 'uniq'))) {
				$check['uniq'] = '1';
			}

			foreach (['host_source', 'name_source'] as $source) {
				if (!in_array((string) ZBX_DISCOVERY_VALUE, array_column($dchecks, $source))) {
					$check[$source] = (string) ZBX_DISCOVERY_VALUE;
				}
			}

			$dchecks[] = $check;
		}

		if (!array_key_exists(self::SNMP_DESCR_KEY, $found)) {
			$dchecks[] = $credentials + ['key_' => self::SNMP_DESCR_KEY, 'ports' => '161'];
		}

		return $dchecks;
	}

	/** The operations of an action as `action.get` gives them, in the form that `action.update` takes. */
	private static function operationsForUpdate(array $operations): array {
		$parts = ['opmessage', 'opmessage_grp', 'opmessage_usr', 'opcommand', 'opcommand_grp', 'opcommand_hst', 'opgroup', 'optemplate', 'optag', 'opinventory'];
		$ids = array_flip(['operationid', 'actionid', 'opmessage_grpid', 'opmessage_usrid', 'opcommand_grpid', 'opcommand_hstid', 'opgroupid', 'optemplateid', 'optagid']);
		$result = [];

		foreach ($operations as $operation) {
			$out = ['operationtype' => $operation['operationtype']];

			foreach ($parts as $part) {
				if (empty($operation[$part])) {
					continue;
				}

				$value = array_key_exists(0, $operation[$part])
					? array_map(static fn (array $item): array => array_diff_key($item, $ids), $operation[$part])
					: array_diff_key($operation[$part], $ids);

				if ($part === 'opmessage' && ($value['default_msg'] ?? 0) == 1) {
					unset($value['subject'], $value['message']);
				}

				$out[$part] = $value;
			}

			$result[] = $out;
		}

		return $result;
	}

	/** True when an operation of the list has the item with these values in its part. */
	private static function hasOperation(array $operations, int $operationtype, string $part, array $values): bool {
		foreach ($operations as $operation) {
			if ($operation['operationtype'] != $operationtype) {
				continue;
			}

			foreach ($operation[$part] ?? [] as $item) {
				if (array_intersect_key($item, $values) == $values) {
					return true;
				}
			}
		}

		return false;
	}

	private function undoAll(): void {
		foreach (array_reverse($this->undo) as $undo) {
			try {
				$undo();
			}
			catch (Throwable $e) {
				// the undo is best effort: the first error is the one that the user sees
			}
		}

		$this->undo = [];
		get_and_clear_messages();
	}

	/**
	 * @param array $input  iprange, discovery_by, proxyid, the SNMP fields, groupid, templateid
	 *
	 * @throws Exception  the message of the first call that failed; the calls before it are undone
	 *
	 * @return array  name, druleid, actionid, enabled_delay: the delay of the rule when it was there and enabled already (it does not scan at once), else null
	 */
	public function discover(array $input): array {
		$iprange = trim((string) ($input['iprange'] ?? ''));
		$proxyid = (string) ($input['proxyid'] ?? '0');

		if (($input['discovery_by'] ?? ZBX_DISCOVERY_BY_SERVER) != ZBX_DISCOVERY_BY_PROXY) {
			$proxyid = '0';
		}
		elseif ($proxyid === '' || $proxyid === '0') {
			throw new Exception(_s('Incorrect value for field "%1$s": cannot be empty.', _('Proxy')));
		}

		$groupid = (string) ($input['groupid'] ?? '');

		if ($groupid === '' || $groupid === '0') {
			throw new Exception(_s('Incorrect value for field "%1$s": cannot be empty.', _('Host group')));
		}

		$templateid = (string) ($input['templateid'] ?? '');
		$name = self::NAME_PREFIX.$iprange;

		if ($proxyid !== '0') {
			$proxies = self::api(API::Proxy()->get(['output' => ['name'], 'proxyids' => [$proxyid]]));

			if (!$proxies) {
				throw new Exception(_('No permissions to referred object or it does not exist!'));
			}

			$name .= ' by '.$proxies[0]['name'];
		}

		// the name holds the range: the text of the API would be about a field that the dialog does not have
		if (mb_strlen($name) > min(DB::getFieldLength('drules', 'name'), DB::getFieldLength('actions', 'name'))) {
			throw new Exception(_s('Incorrect value for field "%1$s": %2$s.', _('IP range'), _('the value is too long')));
		}

		$enabled_delay = null;
		$snmp = self::snmpFromInput($input);
		$this->undo = [];

		try {
			// 1. the rule; it is enabled when its action is there, so no result of a check is lost
			$rules = self::api(API::DRule()->get(['output' => ['druleid', 'proxyid', 'status', 'delay'], 'selectDChecks' => 'extend', 'filter' => ['name' => $name]]));
			$rule = $rules && (string) $rules[0]['proxyid'] === $proxyid ? $rules[0] : null;

			if ($rule === null) {
				$created = self::api(API::DRule()->create([['name' => $name, 'iprange' => $iprange, 'proxyid' => $proxyid, 'status' => DRULE_STATUS_DISABLED,
					'dchecks' => self::dchecks($snmp, [])
				]]));
				$druleid = (string) $created['druleids'][0];
				$this->undo[] = static fn () => API::DRule()->delete([$druleid]);
			}
			else {
				$druleid = (string) $rule['druleid'];
				$enabled_delay = $rule['status'] == DRULE_STATUS_ACTIVE ? (string) $rule['delay'] : null;
				$before = ['druleid' => $druleid, 'status' => (string) $rule['status'], 'dchecks' => array_map(static function (array $check): array {
					unset($check['druleid']);

					return $check;
				}, $rule['dchecks'])];
				self::api(API::DRule()->update([['druleid' => $druleid, 'dchecks' => self::dchecks($snmp, $rule['dchecks'])]]));
				$this->undo[] = static fn () => API::DRule()->update([$before]);
			}

			// 2. the action: this rule and status up; add the host, add it to the group, link the template
			$rule_condition = ['conditiontype' => ZBX_CONDITION_TYPE_DRULE, 'operator' => CONDITION_OPERATOR_EQUAL, 'value' => $druleid];
			$group_operation = ['operationtype' => OPERATION_TYPE_GROUP_ADD, 'opgroup' => [['groupid' => $groupid]]];
			$template_operation = ['operationtype' => OPERATION_TYPE_TEMPLATE_ADD, 'optemplate' => [['templateid' => $templateid]]];
			$actions = self::api(API::Action()->get(['output' => ['actionid', 'status'], 'filter' => ['name' => $name, 'eventsource' => EVENT_SOURCE_DISCOVERY], 'selectOperations' => 'extend',
				'selectFilter' => 'extend'
			]));

			if (!$actions) {
				$operations = [['operationtype' => OPERATION_TYPE_HOST_ADD], $group_operation];

				if ($templateid !== '') {
					$operations[] = $template_operation;
				}

				$filter = ['evaltype' => CONDITION_EVAL_TYPE_AND_OR, 'conditions' => [
					$rule_condition,
					['conditiontype' => ZBX_CONDITION_TYPE_DSTATUS, 'operator' => CONDITION_OPERATOR_EQUAL, 'value' => (string) DOBJECT_STATUS_UP]
				]];
				$created = self::api(API::Action()->create([['name' => $name, 'eventsource' => EVENT_SOURCE_DISCOVERY, 'status' => ACTION_STATUS_ENABLED, 'filter' => $filter, 'operations' => $operations]]));
				$actionid = (string) $created['actionids'][0];
				$this->undo[] = static fn () => API::Action()->delete([$actionid]);
			}
			else {
				$actionid = (string) $actions[0]['actionid'];
				$operations = self::operationsForUpdate($actions[0]['operations']);
				$before = ['actionid' => $actionid, 'status' => $actions[0]['status'], 'operations' => $operations];

				if (!self::hasOperation($operations, OPERATION_TYPE_GROUP_ADD, 'opgroup', ['groupid' => $groupid])) {
					$operations[] = $group_operation;
				}

				if ($templateid !== '' && !self::hasOperation($operations, OPERATION_TYPE_TEMPLATE_ADD, 'optemplate', ['templateid' => $templateid])) {
					$operations[] = $template_operation;
				}

				$update = ['actionid' => $actionid, 'status' => ACTION_STATUS_ENABLED, 'operations' => $operations];

				// An action that is left from a deleted rule has lost its condition of the rule: enabled as it is, it would act for every rule.
				if ($rule === null) {
					$filter = $actions[0]['filter'];

					if ($filter['evaltype'] == CONDITION_EVAL_TYPE_EXPRESSION || $filter['evaltype'] == CONDITION_EVAL_TYPE_OR) {
						throw new Exception(_s('Action "%1$s" exists and does not limit itself to the new discovery rule. Rename or delete it.', $name));
					}

					$conditions = array_map(static fn (array $condition): array => array_intersect_key($condition,
						array_flip(['conditiontype', 'operator', 'value', 'value2'])), $filter['conditions']);
					$update['filter'] = ['evaltype' => $filter['evaltype'], 'conditions' => array_merge($conditions, [$rule_condition])];
				}

				self::api(API::Action()->update([$update]));
				$this->undo[] = static fn () => API::Action()->update([$before]);
			}

			// 3. the start
			self::api(API::DRule()->update([['druleid' => $druleid, 'status' => DRULE_STATUS_ACTIVE]]));
		}
		catch (Exception $e) {
			$message = $e->getMessage();
			$this->undoAll();

			throw new Exception($message);
		}

		return ['name' => $name, 'druleid' => $druleid, 'actionid' => $actionid, 'enabled_delay' => $enabled_delay];
	}
}
