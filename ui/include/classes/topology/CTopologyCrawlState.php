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
 * The state block of the topology page (UI §12.12, task 055 part 4): for each network discovery rule in topology mode that the user may read, running or idle (a cycle in the last delay), the last cycle,
 * the hosts that it created (tag `topology.crawl` with the rule), and the counts of `topologycrawl.get` by reason, each with the Devices that it counts (at most LIMIT of them), so that the page can draw
 * them. The read changes nothing: a rule works until the operator disables it (D158).
 */
class CTopologyCrawlState {

	public const LIMIT = 300;

	public const STATE_RUNNING = 'running';
	public const STATE_IDLE = 'idle';
	public const STATE_DISABLED = 'disabled';

	/** @return array[]  one object per rule: druleid, name, iprange, state, delay, last_cycle (0: none), hosts, reasons: [{reason, count, deviceids}], rule_url, action_url */
	public static function read(): array {
		$rules = API::DRule()->get(['output' => ['druleid', 'name', 'iprange', 'delay', 'status', 'target_type'], 'filter' => ['target_type' => ZBX_DRULE_TARGET_TOPOLOGY], 'sortfield' => 'name']);

		if (!$rules) {
			return [];
		}

		$druleids = array_column($rules, 'druleid');
		$last = [];
		$result_set = DBselect('SELECT druleid,MAX(CASE WHEN lastup>lastdown THEN lastup ELSE lastdown END) AS clock FROM dhosts WHERE '.dbConditionInt('druleid', $druleids).' GROUP BY druleid');

		while ($row = DBfetch($result_set)) {
			$last[$row['druleid']] = (int) $row['clock'];
		}

		$actions = [];

		foreach (API::Action()->get(['output' => ['actionid', 'name'], 'filter' => ['eventsource' => EVENT_SOURCE_DISCOVERY], 'selectFilter' => 'extend']) as $action) {
			foreach ($action['filter']['conditions'] ?? [] as $condition) {
				if ($condition['conditiontype'] == ZBX_CONDITION_TYPE_DRULE) {
					$actions[$condition['value']] = $action;
				}
			}
		}

		$now = time();
		$objects = [];

		foreach ($rules as $rule) {
			$id = (string) $rule['druleid'];
			$counts = API::TopologyCrawl()->get(['druleids' => [$id], 'countOutput' => true, 'groupCount' => true]) ?: [];
			$count_by = array_column($counts, 'rowscount', 'reason');
			$reasons = [];

			foreach (CTopologyGets::CRAWL_REASONS as $reason) {
				if (!isset($count_by[$reason])) {
					continue;
				}

				$rows = API::TopologyCrawl()->get(['druleids' => [$id], 'reasons' => [$reason], 'output' => ['deviceid'], 'limit' => self::LIMIT]) ?: [];
				$reasons[] = ['reason' => $reason, 'count' => (int) $count_by[$reason], 'deviceids' => array_column($rows, 'deviceid')];
			}

			$delay = timeUnitToSeconds((string) $rule['delay']) ?: 3600;
			$state = $rule['status'] == DRULE_STATUS_DISABLED ? self::STATE_DISABLED
				: (($last[$id] ?? 0) >= $now - $delay ? self::STATE_RUNNING : self::STATE_IDLE);
			$hosts = API::Host()->get(['countOutput' => true, 'tags' => [['tag' => CTopologyCrawlSetup::TAG, 'value' => $id, 'operator' => TAG_OPERATOR_EQUAL]], 'evaltype' => TAG_EVAL_TYPE_AND_OR]);
			$objects[] = [
				'druleid' => $id, 'name' => $rule['name'], 'iprange' => $rule['iprange'], 'state' => $state, 'delay' => $rule['delay'], 'last_cycle' => $last[$id] ?? 0, 'hosts' => (int) $hosts,
				'reasons' => $reasons, 'actionid' => isset($actions[$id]) ? (string) $actions[$id]['actionid'] : null,
				'rule_url' => self::ruleUrl($rule['name']),
				'action_url' => isset($actions[$id]) ? self::actionUrl($actions[$id]['name']) : null,
				'hosts_url' => (new CUrl('zabbix.php'))->setArgument('action', 'host.list')->setArgument('filter_tags', [['tag' => CTopologyCrawlSetup::TAG, 'operator' => (string) TAG_OPERATOR_EQUAL,
					'value' => $id]])->setArgument('filter_set', '1')->getUrl()
			];
		}

		return $objects;
	}

	/** The list of discovery rules, filtered to the rule. */
	public static function ruleUrl(string $name): string {
		return (new CUrl('zabbix.php'))->setArgument('action', 'discovery.list')->setArgument('filter_name', $name)->setArgument('filter_set', '1')->getUrl();
	}

	/** The list of discovery actions, filtered to the action. */
	public static function actionUrl(string $name): string {
		return (new CUrl('zabbix.php'))->setArgument('action', 'action.list')->setArgument('eventsource', EVENT_SOURCE_DISCOVERY)->setArgument('filter_name', $name)
			->setArgument('filter_set', '1')->getUrl();
	}

}
