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
 * "Discover network" (UI spec §12.12, FR-C O-19, D150, D224): the dialog saves the objects of the crawl in one step through the API: the start host when it is new (`host.create`), the
 * discovery rule in topology mode (`drule.create`, or `drule.update` of the rule that this dialog made before for the same allowed subnets), its action (`action.create` or `.update`) and the start
 * of the rule. An error of any call undoes the calls before it: nothing half-made stays.
 *
 * The rule has two SNMP checks: sysName (unique, the name of a new host) and sysDescr, which the base action does not use: the user adds discovery actions with the condition "Received value
 * contains ..." to link templates by vendor. A second "Discover" changes only the credentials of these two checks (and adds one that is missing), enables the rule and the action, and adds the
 * host group, the template and the tag to the action when they are not there. It removes and replaces nothing of the user.
 *
 * The names are "Topology: discover <subnets>" (rule and action). The rule is found by that name and by the same set of subnets, so a second "Discover" updates and does not duplicate.
 * The start of the rule: a new rule is due when it is made; an old one that is disabled is enabled (the configuration cache queues it at once); an old one that runs is left to its delay and to the
 * wake of the run manager after each run (server/026), which starts it when a run brought a new target.
 */
class CTopologyCrawlSetup {

	public const NAME_PREFIX = 'Topology: discover ';
	public const TEMPLATE_NAME = 'Topology by SNMP';
	public const TAG = 'topology.crawl';
	public const SNMP_KEY = '1.3.6.1.2.1.1.5.0';
	public const SNMP_DESCR_KEY = '1.3.6.1.2.1.1.1.0';

	/** The calls that undo what was done, last first */
	private array $undo = [];

	/** The name of the rule and its action: the subnets as typed, once each, separated by commas */
	public static function name(array $subnets): string {
		return self::NAME_PREFIX.implode(',', $subnets);
	}

	/** @return string[]  the allowed subnets of the text of the dialog (commas, spaces, new lines), each once, in the order given */
	public static function subnets(string $text): array {
		return array_values(array_unique(array_filter(array_map('trim', preg_split('/[\s,]+/', $text) ?: []), static fn (string $item): bool => $item !== '')));
	}

	/** The /24 of an IPv4 address, "" when it is not one (the default of "Allowed subnets") */
	public static function defaultSubnet(string $address): string {
		return preg_match('/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.\d{1,3}$/', trim($address), $m) ? $m[1].'.'.$m[2].'.'.$m[3].'.0/24' : '';
	}

	/**
	 * The button is shown to a user who may create discovery rules, discovery actions and hosts (in at least one host group) and has Manage topology. A Super admin may all of it.
	 */
	public static function mayDiscover(CController $controller): bool {
		if (CWebUser::isGuest()) {
			return false;
		}

		if (CWebUser::getType() != USER_TYPE_SUPER_ADMIN) {
			if (CWebUser::getType() < USER_TYPE_ZABBIX_ADMIN || !$controller->checkAccess(CRoleHelper::ACTIONS_MANAGE_TOPOLOGY)
					|| !$controller->checkAccess(CRoleHelper::UI_CONFIGURATION_DISCOVERY)
					|| !$controller->checkAccess(CRoleHelper::UI_CONFIGURATION_DISCOVERY_ACTIONS)
					|| !$controller->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS)) {
				return false;
			}
		}

		return (bool) API::HostGroup()->get(['output' => [], 'editable' => true, 'limit' => 1]);
	}

	/** The result of a call of the API: a refusal is an exception with the text of the API. */
	private static function api($result) {
		if ($result === false) {
			throw new Exception(implode(' ', array_column(get_and_clear_messages(), 'message')) ?: _('The call failed.'));
		}

		return $result;
	}

	/** The SNMP interface of a host as the details of the check of the rule: version, community, the v3 fields */
	private static function snmpOfHost(string $hostid): array {
		$interfaces = self::api(API::HostInterface()->get(['output' => ['details', 'ip', 'main'], 'hostids' => [$hostid], 'filter' => ['type' => INTERFACE_TYPE_SNMP]]));

		if (!$interfaces) {
			throw new Exception(_('The start host has no SNMP interface.'));
		}

		usort($interfaces, static fn (array $a, array $b): int => (int) $b['main'] <=> (int) $a['main']);      // the default interface first

		return ['address' => (string) $interfaces[0]['ip'], 'details' => $interfaces[0]['details']];
	}

	/** The details of an SNMP interface from the credential fields of the dialog */
	private static function snmpFromInput(array $input): array {
		$version = (int) ($input['snmp_version'] ?? SNMP_V2C);
		$snmp = ['version' => (string) $version, 'bulk' => (string) SNMP_BULK_ENABLED, 'max_repetitions' => '10'];

		if ($version == SNMP_V3) {
			$snmp += ['securityname' => (string) ($input['snmp_securityname'] ?? ''), 'securitylevel' => (string) ($input['snmp_securitylevel'] ?? ITEM_SNMPV3_SECURITYLEVEL_NOAUTHNOPRIV),
				'authprotocol' => (string) ($input['snmp_authprotocol'] ?? ITEM_SNMPV3_AUTHPROTOCOL_MD5), 'authpassphrase' => (string) ($input['snmp_authpassphrase'] ?? ''),
				'privprotocol' => (string) ($input['snmp_privprotocol'] ?? ITEM_SNMPV3_PRIVPROTOCOL_DES), 'privpassphrase' => (string) ($input['snmp_privpassphrase'] ?? ''),
				'contextname' => (string) ($input['snmp_contextname'] ?? '')
			];
		}
		else {
			$snmp['community'] = (string) ($input['snmp_community'] ?? 'public');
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
	 * The existing rule of this dialog for the same set of subnets, or null.
	 */
	private static function findRule(array $subnets): ?array {
		$wanted = $subnets;
		sort($wanted);

		foreach (self::api(API::DRule()->get(['output' => ['druleid', 'name', 'iprange', 'status', 'delay'], 'selectDChecks' => 'extend'])) as $rule) {
			if ((int) ($rule['target_type'] ?? ZBX_DRULE_TARGET_TOPOLOGY) != ZBX_DRULE_TARGET_TOPOLOGY || strpos($rule['name'], self::NAME_PREFIX) !== 0) {
				continue;
			}

			$have = self::subnets($rule['iprange']);
			sort($have);

			if ($have === $wanted) {
				return $rule;
			}
		}

		return null;
	}

	/**
	 * @param array $input  start_hostid (an existing host) or start_ip with snmp_version, snmp_community and the v3 fields; subnets; groupid; templateid; with start_hostid and snmp_version the SNMP
	 *                      fields replace the credentials of the start host
	 *
	 * @throws Exception  the message of the first call that failed; the calls before it are undone
	 *
	 * @return array  druleid, actionid, hostid, host_created, rule_created, action_created, name
	 */
	public function discover(array $input): array {
		$subnets = self::subnets((string) ($input['subnets'] ?? ''));

		if (!$subnets) {
			throw new Exception(_s('Incorrect value for field "%1$s": cannot be empty.', _('Allowed subnets')));
		}

		$groupid = (string) ($input['groupid'] ?? '');
		$templateid = (string) ($input['templateid'] ?? '');

		if ($groupid === '' || $groupid === '0') {
			throw new Exception(_s('Incorrect value for field "%1$s": cannot be empty.', _('Host group')));
		}

		$name = self::name($subnets);
		$result = ['name' => $name, 'host_created' => false, 'rule_created' => false, 'action_created' => false];
		$this->undo = [];

		try {
			// 1. the start host
			if (($input['start_hostid'] ?? '') !== '' && ($input['start_hostid'] ?? '0') !== '0') {
				$hostid = (string) $input['start_hostid'];
				$hosts = self::api(API::Host()->get(['output' => ['hostid'], 'hostids' => [$hostid], 'editable' => false]));

				if (!$hosts) {
					throw new Exception(_('No permissions to referred object or it does not exist!'));
				}

				// the credentials of the discovery check: those of the start host, unless the dialog gives others
				$snmp = array_key_exists('snmp_version', $input) ? self::snmpFromInput($input) : self::snmpOfHost($hostid)['details'];
			}
			else {
				$ip = trim((string) ($input['start_ip'] ?? ''));

				if ($ip === '') {
					throw new Exception(_s('Incorrect value for field "%1$s": cannot be empty.', _('Start from')));
				}

				$snmp = self::snmpFromInput($input);

				$created = self::api(API::Host()->create([
					'host' => $ip,
					'interfaces' => [['type' => INTERFACE_TYPE_SNMP, 'main' => INTERFACE_PRIMARY, 'useip' => INTERFACE_USE_IP, 'ip' => $ip, 'dns' => '', 'port' => '161', 'details' => $snmp]],
					'groups' => [['groupid' => $groupid]],
					'templates' => $templateid !== '' ? [['templateid' => $templateid]] : []
				]));
				$hostid = (string) $created['hostids'][0];
				$result['host_created'] = true;
				$this->undo[] = static fn () => API::Host()->delete([$hostid]);
			}

			$result['hostid'] = $hostid;

			// 2. the rule
			$rule = self::findRule($subnets);
			$dchecks = self::dchecks($snmp, $rule['dchecks'] ?? []);

			if ($rule === null) {
				$created = self::api(API::DRule()->create([['name' => $name, 'iprange' => implode(',', $subnets), 'delay' => '1m', 'status' => DRULE_STATUS_ACTIVE, 'target_type' => ZBX_DRULE_TARGET_TOPOLOGY,
					'dchecks' => $dchecks
				]]));
				$druleid = (string) $created['druleids'][0];
				$result['rule_created'] = true;
				$this->undo[] = static fn () => API::DRule()->delete([$druleid]);
			}
			else {
				$druleid = (string) $rule['druleid'];
				$name = $result['name'] = (string) $rule['name'];      // the name that the dialog gave it the first time: the action is found by it
				$before = ['druleid' => $druleid, 'status' => (string) $rule['status'], 'dchecks' => array_map(static function (array $check): array {
					unset($check['druleid']);

					return $check;
				}, $rule['dchecks'])];
				self::api(API::DRule()->update([['druleid' => $druleid, 'status' => DRULE_STATUS_ACTIVE, 'dchecks' => $dchecks]]));
				$this->undo[] = static fn () => API::DRule()->update([$before]);
			}

			$result['druleid'] = $druleid;

			// 3. the action: this rule and status up; add the host, add it to the group, link the template, tag topology.crawl
			$rule_condition = ['conditiontype' => ZBX_CONDITION_TYPE_DRULE, 'operator' => CONDITION_OPERATOR_EQUAL, 'value' => $druleid];
			$group_operation = ['operationtype' => OPERATION_TYPE_GROUP_ADD, 'opgroup' => [['groupid' => $groupid]]];
			$template_operation = ['operationtype' => OPERATION_TYPE_TEMPLATE_ADD, 'optemplate' => [['templateid' => $templateid]]];
			$tag_operation = ['operationtype' => OPERATION_TYPE_HOST_TAGS_ADD, 'optag' => [['tag' => self::TAG, 'value' => $druleid]]];
			$actions = self::api(API::Action()->get(['output' => ['actionid', 'status'], 'filter' => ['name' => $name, 'eventsource' => EVENT_SOURCE_DISCOVERY], 'selectOperations' => 'extend',
				'selectFilter' => 'extend'
			]));

			if (!$actions) {
				$operations = [['operationtype' => OPERATION_TYPE_HOST_ADD], $group_operation];

				if ($templateid !== '') {
					$operations[] = $template_operation;
				}

				$operations[] = $tag_operation;
				$filter = ['evaltype' => CONDITION_EVAL_TYPE_AND_OR, 'conditions' => [
					$rule_condition,
					['conditiontype' => ZBX_CONDITION_TYPE_DSTATUS, 'operator' => CONDITION_OPERATOR_EQUAL, 'value' => (string) DOBJECT_STATUS_UP]
				]];
				$created = self::api(API::Action()->create([['name' => $name, 'eventsource' => EVENT_SOURCE_DISCOVERY, 'status' => ACTION_STATUS_ENABLED, 'filter' => $filter, 'operations' => $operations]]));
				$actionid = (string) $created['actionids'][0];
				$result['action_created'] = true;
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

				if (!self::hasOperation($operations, OPERATION_TYPE_HOST_TAGS_ADD, 'optag', ['tag' => self::TAG, 'value' => $druleid])) {
					$operations[] = $tag_operation;
				}

				$update = ['actionid' => $actionid, 'status' => ACTION_STATUS_ENABLED, 'operations' => $operations];

				// An action that is left from a deleted rule has lost its condition of the rule: enabled as it is, it would act for every rule.
				if ($result['rule_created']) {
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

			$result['actionid'] = $actionid;
		}
		catch (Exception $e) {
			$message = $e->getMessage();
			$this->undoAll();

			throw new Exception($message);
		}

		return $result;
	}
}
