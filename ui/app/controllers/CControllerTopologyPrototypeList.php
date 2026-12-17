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
 * The topology prototypes of a discovery rule or discovery rule prototype (task 210, task 222): one prototype per rule in release 1. Those of a discovered rule are read only.
 */
class CControllerTopologyPrototypeList extends CController {

	private array $parent_discovery = [];

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'context' =>			'required|in '.implode(',', ['host', 'template']),
			'parent_discoveryid' =>	'required|db items.itemid'
		]);

		if (!$ret) {
			$this->setResponse(new CControllerResponseFatal());
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		if (!($this->getInput('context') === 'host'
				? $this->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS)
				: $this->checkAccess(CRoleHelper::UI_CONFIGURATION_TEMPLATES))) {
			return false;
		}

		$parent = CTopologyPrototypeHelper::getParent($this->getInput('parent_discoveryid'));

		if ($parent === null) {
			return false;
		}

		$this->parent_discovery = $parent;

		return true;
	}

	protected function doAction(): void {
		$prototypes = API::TopologyPrototype()->get([
			'output' => ['topology_prototypeid', 'itemid', 'templateid', 'kind', 'source', 'source_macro', 'discover'],
			'selectFields' => ['name', 'value'],
			'discoveryids' => $this->parent_discovery['itemid'],
			'editable' => true
		]);

		$discovered = CTopologyPrototypeHelper::isDiscovered($this->parent_discovery);

		$response = new CControllerResponseData([
			'parent_discoveryid' => $this->parent_discovery['itemid'],
			'discovery_rule' => $this->parent_discovery,
			'context' => $this->getInput('context'),
			'topology_prototypes' => $prototypes,
			'can_create' => !$prototypes && !$discovered,
			// one prototype per rule: said in place of the button; a rule made by LLD shows neither
			'has_the_one' => $prototypes && !$discovered,
			'read_only' => $discovered,
			'csrf_token' => CCsrfTokenHelper::get('topologyprototype'),
			'user' => ['debug_mode' => $this->getDebugMode()]
		]);
		$response->setTitle(_('Topology prototypes'));
		$this->setResponse($response);
	}
}
