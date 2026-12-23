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
			'status' => $is_super ? $status : array_diff_key($status, ['summary' => null, 'error' => null]),
			'summary' => $is_super ? $summary : null,
			'result' => CTopologyRunSummary::result($status['status'] ?? null, $summary),
			'user' => ['debug_mode' => $this->getDebugMode()]
		]));
	}
}
