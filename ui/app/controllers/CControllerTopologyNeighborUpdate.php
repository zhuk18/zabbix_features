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
 * Disable or enable neighbors (task 213): a disabled one is ignored by the run.
 */
class CControllerTopologyNeighborUpdate extends CController {

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'rowids' =>			'required|array_db topo_lld_row.topo_lld_rowid'
		]);

		if (!$ret) {
			$this->setResponse(new CControllerResponseFatal());
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		return $this->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS);
	}

	protected function doAction(): void {
		// two actions, one controller: topologyneighbor.disable and topologyneighbor.enable
		$disabled = $this->getAction() === 'topologyneighbor.disable' ? 1 : 0;
		$result = API::TopologyNeighbor()->update(array_map(
			static fn(string $id): array => ['topo_lld_rowid' => $id, 'disabled' => $disabled], array_values($this->getInput('rowids'))
		));

		// the filter of the list is in the profile
		$url = (new CUrl('zabbix.php'))->setArgument('action', 'topologyneighbor.list');

		$response = new CControllerResponseRedirect($url);

		if ($result) {
			CMessageHelper::setSuccessTitle($disabled ? _('Neighbors disabled') : _('Neighbors enabled'));
		}
		else {
			CMessageHelper::setErrorTitle($disabled ? _('Cannot disable neighbors') : _('Cannot enable neighbors'));
		}

		$this->setResponse($response);
	}
}
