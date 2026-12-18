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
 * Form of a topology prototype (task 210), a modal window (task 221): one block per section (LLD spec 2.34 §2.6), each with a box that adds or removes the section; a block offers the contract
 * fields of its section, a field left empty keeps the contract macro.
 */
class CControllerTopologyPrototypeEdit extends CController {

	private array $parent_discovery = [];
	private array $prototype = [];

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'context' =>				'required|in '.implode(',', ['host', 'template']),
			'parent_discoveryid' =>		'required|db items.itemid',
			'topology_prototypeid' =>	'db topology_prototype.topology_prototypeid'
		]);

		if (!$ret) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => [
					'messages' => array_column(get_and_clear_messages(), 'message')
				]
			])]));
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

		if ($this->hasInput('topology_prototypeid')) {
			$prototype = API::TopologyPrototype()->get([
				'output' => ['topology_prototypeid', 'itemid', 'templateid', 'discover', 'description'],
				'selectSections' => ['section', 'source', 'source_macro', 'name_template', 'key_template', 'fields'],
				'topology_prototypeids' => $this->getInput('topology_prototypeid'),
				'discoveryids' => $this->parent_discovery['itemid'],
				'editable' => true
			]);

			if (!$prototype) {
				return false;
			}

			$this->prototype = $prototype[0];
		}

		return true;
	}

	protected function doAction(): void {
		$p = $this->prototype + ['topology_prototypeid' => '0', 'templateid' => '0', 'discover' => CTopologyRulePrototype::DISCOVER,
			'description' => '', 'sections' => []
		];

		$response = new CControllerResponseData([
			'parent_discoveryid' => $this->parent_discovery['itemid'],
			'discovery_rule' => $this->parent_discovery,
			'context' => $this->getInput('context'),
			'prototype' => $p,
			'inherited' => bccomp((string) $p['templateid'], '0') != 0,
			'discovered' => CTopologyPrototypeHelper::isDiscovered($this->parent_discovery),
			'sections' => array_column($p['sections'], null, 'section'),
			'contract_fields' => array_combine(CTopologyRulePrototype::getSections(),
				array_map([CTopologyRulePrototype::class, 'getContractFields'], CTopologyRulePrototype::getSections())
			),
			'csrf_token' => CCsrfTokenHelper::get('topologyprototype'),
			'user' => ['debug_mode' => $this->getDebugMode()]
		]);
		$this->setResponse($response);
	}
}
