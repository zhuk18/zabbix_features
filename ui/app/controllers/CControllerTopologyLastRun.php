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
 * The window "Last run" of the topology page (UI spec §12.7, D197): the run summary and "Needs attention", read when the window opens. For Admin and Super admin. The counts and the lists
 * of the run are of the whole installation, so only a Super admin gets them (access spec §3.10); an Admin gets the state and the times of the run.
 */
class CControllerTopologyLastRun extends CController {

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		return $this->validateInput([]);
	}

	protected function checkPermissions(): bool {
		return $this->getUserType() >= USER_TYPE_ZABBIX_ADMIN && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY);
	}

	protected function doAction(): void {
		$status = CTopologyRunRow::status();
		$state = CTopologyRunRow::state();

		// while a run works the window shows the running run
		if ($state['locked'] && ($status['status'] ?? '') === 'running') {
			$status['finished_at'] = null;
		}

		$is_super = $this->getUserType() == USER_TYPE_SUPER_ADMIN;
		$summary = is_array($status['summary'] ?? null) ? $status['summary'] : null;

		$this->setResponse(new CControllerResponseData([
			'status' => $is_super ? $status : array_diff_key($status, ['summary' => null, 'error' => null, 'crash' => null]),
			'crash' => $is_super ? self::stoppedRun($status['crash'] ?? null) : null,
			'summary' => $is_super ? $summary : null,
			'result' => CTopologyRunSummary::result($status['status'] ?? null, $summary),
			// the two groups of the filter "Show" of "Neighbors", counted by the same API parameter: the window and the list give the same number (D244). A run from before the key `neighbors`
			// (D228) has no such line.
			'neighbor_counts' => $is_super && isset($summary['neighbors']) ? [
				'used' => API::TopologyNeighbor()->get(['used' => 1, 'countOutput' => true]),
				'not-used' => API::TopologyNeighbor()->get(['used' => 0, 'countOutput' => true])
			] : null,
			'user' => ['debug_mode' => $this->getDebugMode()]
		]));
	}

	/**
	 * The run that stopped (UI spec §12.7, D222): the host and the step where it stopped, and each topology rule of this host with the state of its data since the crash. Without a host (a global
	 * step), or with a host that the user can't read, the step only.
	 *
	 * @param array|null $crash  "crash" of the run row: the mark of the step and the state of the rows of its rules (topology-10 §7.1 item 3).
	 *
	 * @return array|null  ['hostid', 'host', 'stage', 'step', 'rules' => [['itemid', 'name', 'state'], ...]]; hostid is null with the step only.
	 */
	private static function stoppedRun(?array $crash): ?array {
		if ($crash === null) {
			return null;
		}

		$mark = is_array($crash['mark'] ?? null) ? $crash['mark'] : [];
		$stopped = ['hostid' => null, 'host' => null, 'stage' => (string) ($mark['stage'] ?? ''), 'step' => (string) ($mark['step'] ?? ''), 'rules' => []];

		$hosts = array_key_exists('hostid', $mark)
			? API::Host()->get(['output' => ['hostid', 'name'], 'hostids' => [$mark['hostid']]])
			: [];

		if (!$hosts) {
			return $stopped;
		}

		$stopped['hostid'] = $hosts[0]['hostid'];
		$stopped['host'] = $hosts[0]['name'];
		$states = array_column($crash['snapshot_states'] ?? [], 'state', 'itemid');
		$rules = DBselect(
			'SELECT i.itemid,i.name FROM items i'.
			' WHERE '.dbConditionId('i.hostid', [$stopped['hostid']]).' AND '.CTopologyRunRow::RULE_IS_TOPOLOGY.
			' ORDER BY i.name'
		);

		while ($rule = DBfetch($rules)) {
			$stopped['rules'][] = ['itemid' => $rule['itemid'], 'name' => $rule['name'], 'state' => $states[$rule['itemid']] ?? 'unavailable'];
		}

		return $stopped;
	}
}
