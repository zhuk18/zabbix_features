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
 * Disable or enable topology observations (task 213): a disabled observation is ignored by the run.
 */
class CControllerTopologyObservationUpdate extends CController {

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'rowids' =>			'required|array_db topo_lld_row.topo_lld_rowid',
			'deviceid' =>		'id',
			'portid' =>			'id'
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
		// two actions, one controller: topologyobservation.disable and topologyobservation.enable
		$disabled = $this->getAction() === 'topologyobservation.disable' ? 1 : 0;
		$result = API::TopologyObservationRow()->update(array_map(
			static fn(string $id): array => ['topo_lld_rowid' => $id, 'disabled' => $disabled], array_values($this->getInput('rowids'))
		));

		// the filter of the list is in the profile; the two filters without a field are in the URL
		$url = (new CUrl('zabbix.php'))->setArgument('action', 'topologyobservation.list');

		foreach (['deviceid', 'portid'] as $name) {
			if ($this->hasInput($name)) {
				$url->setArgument($name, $this->getInput($name));
			}
		}

		$response = new CControllerResponseRedirect($url);

		if ($result) {
			CMessageHelper::setSuccessTitle($disabled ? _('Topology observations disabled') : _('Topology observations enabled'));
		}
		else {
			CMessageHelper::setErrorTitle($disabled ? _('Cannot disable topology observations') : _('Cannot enable topology observations'));
		}

		$this->setResponse($response);
	}
}
