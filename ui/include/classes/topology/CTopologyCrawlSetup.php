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
 * "Discover network" (UI spec 0.16 §12.12, FR-C O-19, D150, task 055): the dialog saves the objects of the crawl in one step through the API: the start host when it is new (`host.create`), the
 * discovery rule in topology mode (`drule.create`, or `drule.update` of the rule that this dialog made before for the same allowed subnets), its action (`action.create` or `.update`) and the start
 * of the rule. An error of any call undoes the calls before it: nothing half-made stays.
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

	/** The check of the rule: SNMP sysName.0, unique by that value (as the rule of server/026), with the credentials of the details of an interface (host.create takes the same array) */
	private static function dcheck(array $details): array {
		$version = (int) $details['version'];
		$check = ['type' => $version == SNMP_V1 ? SVC_SNMPv1 : ($version == SNMP_V3 ? SVC_SNMPv3 : SVC_SNMPv2c), 'key_' => self::SNMP_KEY, 'ports' => '161', 'uniq' => '1',
			'host_source' => (string) ZBX_DISCOVERY_VALUE, 'name_source' => (string) ZBX_DISCOVERY_VALUE
		];

		if ($version == SNMP_V3) {
			foreach (['securityname' => 'snmpv3_securityname', 'securitylevel' => 'snmpv3_securitylevel', 'authprotocol' => 'snmpv3_authprotocol', 'authpassphrase' => 'snmpv3_authpassphrase',
					'privprotocol' => 'snmpv3_privprotocol', 'privpassphrase' => 'snmpv3_privpassphrase', 'contextname' => 'snmpv3_contextname'] as $from => $to) {
				if (array_key_exists($from, $details)) {
					$check[$to] = (string) $details[$from];
				}
			}
		}
		else {
			$check['snmp_community'] = (string) ($details['community'] ?? 'public');
		}

		return $check;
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
	 * @param array $input  start_hostid (an existing host) or start_ip with snmp_version, snmp_community and the v3 fields; subnets; groupid; templateid; keep (bool)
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

				$snmp = self::snmpOfHost($hostid)['details'];
			}
			else {
				$ip = trim((string) ($input['start_ip'] ?? ''));

				if ($ip === '') {
					throw new Exception(_s('Incorrect value for field "%1$s": cannot be empty.', _('Start from')));
				}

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
			$dchecks = [self::dcheck($snmp)];
			$rule = self::findRule($subnets);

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
					unset($check['dcheckid'], $check['druleid']);

					return $check;
				}, $rule['dchecks'] ?? [])];
				self::api(API::DRule()->update([['druleid' => $druleid, 'status' => DRULE_STATUS_ACTIVE, 'dchecks' => $dchecks]]));
				$this->undo[] = static fn () => API::DRule()->update([$before]);
			}

			$result['druleid'] = $druleid;

			// 3. the action: this rule and status up; add the host, add it to the group, link the template, tag topology.crawl
			$operations = [
				['operationtype' => OPERATION_TYPE_HOST_ADD],
				['operationtype' => OPERATION_TYPE_GROUP_ADD, 'opgroup' => [['groupid' => $groupid]]]
			];

			if ($templateid !== '') {
				$operations[] = ['operationtype' => OPERATION_TYPE_TEMPLATE_ADD, 'optemplate' => [['templateid' => $templateid]]];
			}

			$operations[] = ['operationtype' => OPERATION_TYPE_HOST_TAGS_ADD, 'optag' => [['tag' => self::TAG, 'value' => $druleid]]];
			$filter = ['evaltype' => CONDITION_EVAL_TYPE_AND_OR, 'conditions' => [
				['conditiontype' => ZBX_CONDITION_TYPE_DRULE, 'operator' => CONDITION_OPERATOR_EQUAL, 'value' => $druleid],
				['conditiontype' => ZBX_CONDITION_TYPE_DSTATUS, 'operator' => CONDITION_OPERATOR_EQUAL, 'value' => (string) DOBJECT_STATUS_UP]
			]];
			$actions = self::api(API::Action()->get(['output' => ['actionid', 'status'], 'filter' => ['name' => $name, 'eventsource' => EVENT_SOURCE_DISCOVERY], 'selectOperations' => 'extend',
				'selectFilter' => 'extend'
			]));

			if (!$actions) {
				$created = self::api(API::Action()->create([['name' => $name, 'eventsource' => EVENT_SOURCE_DISCOVERY, 'status' => ACTION_STATUS_ENABLED, 'filter' => $filter, 'operations' => $operations]]));
				$actionid = (string) $created['actionids'][0];
				$result['action_created'] = true;
				$this->undo[] = static fn () => API::Action()->delete([$actionid]);
			}
			else {
				$actionid = (string) $actions[0]['actionid'];
				$before = self::api(API::Action()->get(['output' => ['actionid', 'status'], 'actionids' => [$actionid], 'selectOperations' => 'extend', 'selectFilter' => 'extend']))[0];
				self::api(API::Action()->update([['actionid' => $actionid, 'status' => ACTION_STATUS_ENABLED, 'filter' => $filter, 'operations' => $operations]]));
				$this->undo[] = static function () use ($before) {
					foreach ($before['operations'] as &$operation) {
						unset($operation['operationid'], $operation['actionid']);

						foreach (['opgroup', 'optemplate', 'optag'] as $part) {
							foreach ($operation[$part] ?? [] as &$item) {
								unset($item['operationid'], $item['optagid'], $item['opgroupid'], $item['optemplateid']);
							}
							unset($item);
						}
					}
					unset($operation);

					foreach ($before['filter']['conditions'] ?? [] as &$condition) {
						unset($condition['conditionid'], $condition['actionid']);
					}
					unset($condition);

					return API::Action()->update([['actionid' => $before['actionid'], 'status' => $before['status'], 'filter' => $before['filter'], 'operations' => $before['operations']]]);
				};
			}

			$result['actionid'] = $actionid;
		}
		catch (Exception $e) {
			$message = $e->getMessage();
			$this->undoAll();

			throw new Exception($message);
		}

		// "Keep discovering" (off: the page disables the rule after a cycle with no target, §12.12) is a setting of the dialog that the page needs on its next read: the tag of the rule's action is
		// no place for it, so it is kept in the profile of the user as a list of rules
		self::setKeep($result['druleid'], !empty($input['keep']));

		return $result;
	}

	private const PROFILE_KEEP = 'web.topology.crawl.keep';

	/** @return array  druleid => ['keep' => bool, 'since' => the time of the last "Discover"]: "Keep discovering" of the rules that this user made with the dialog (a setting of the user's profile: the rule has no place for it; a rule
	 *  that this user did not make with the dialog is kept) */
	public static function keepOf(): array {
		return (array) (json_decode((string) CProfile::get(self::PROFILE_KEEP, '{}'), true) ?: []);
	}

	private static function setKeep(string $druleid, bool $keep): void {
		$list = self::keepOf();
		$list[$druleid] = ['keep' => $keep, 'since' => time()];
		CProfile::update(self::PROFILE_KEEP, json_encode($list), PROFILE_TYPE_STR);
	}
}
