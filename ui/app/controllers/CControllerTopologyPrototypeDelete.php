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
 * Delete topology prototypes (task 210).
 */
class CControllerTopologyPrototypeDelete extends CController {

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'context' =>				'required|in '.implode(',', ['host', 'template']),
			'parent_discoveryid' =>		'required|db items.itemid',
			'topology_prototypeids' =>	'required|array_db topology_prototype.topology_prototypeid'
		]);

		if (!$ret) {
			$this->setResponse(new CControllerResponseFatal());
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		return $this->getInput('context') === 'host'
			? $this->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS)
			: $this->checkAccess(CRoleHelper::UI_CONFIGURATION_TEMPLATES);
	}

	protected function doAction(): void {
		$result = API::TopologyPrototype()->delete($this->getInput('topology_prototypeids'));

		$response = new CControllerResponseRedirect((new CUrl('zabbix.php'))
			->setArgument('action', 'topologyprototype.list')
			->setArgument('context', $this->getInput('context'))
			->setArgument('parent_discoveryid', $this->getInput('parent_discoveryid'))
		);

		if ($result) {
			CMessageHelper::setSuccessTitle(_('Topology prototype deleted'));
		}
		else {
			CMessageHelper::setErrorTitle(_('Cannot delete topology prototype'));
		}

		$this->setResponse($response);
	}
}
