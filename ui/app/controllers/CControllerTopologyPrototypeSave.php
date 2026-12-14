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
 * Create or update a topology prototype (task 210): the API does the validation; a failure goes back to the form with the input.
 */
class CControllerTopologyPrototypeSave extends CController {

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'context' =>				'required|in '.implode(',', ['host', 'template']),
			'parent_discoveryid' =>		'required|db items.itemid',
			'topology_prototypeid' =>	'db topology_prototype.topology_prototypeid',
			'kind' =>					'required|in '.implode(',', CTopologyRulePrototype::getKinds()),
			'source' =>					'in '.implode(',', [CTopologyRulePrototype::SOURCE_MACRO, CTopologyRulePrototype::SOURCE_LLDP,
				CTopologyRulePrototype::SOURCE_CDP
			]),
			'source_macro' =>			'string',
			'name_template' =>			'string',
			'key_template' =>			'string',
			'discover' =>				'in '.implode(',', [CTopologyRulePrototype::DISCOVER, CTopologyRulePrototype::NO_DISCOVER]),
			'field' =>					'array'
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
		$fields = [];

		foreach ($this->getInput('field', []) as $name => $value) {
			if (is_string($value) && $value !== '') {
				$fields[] = ['name' => (string) $name, 'value' => $value];
			}
		}

		$kind = (int) $this->getInput('kind');
		$tp = ['kind' => $kind, 'fields' => $fields, 'discover' => (int) $this->getInput('discover', 0)];

		if ($kind == ZBX_TOPOLOGY_TYPE_NEIGHBORS) {
			$tp['source'] = (int) $this->getInput('source', 0);
			$tp['source_macro'] = $tp['source'] == CTopologyRulePrototype::SOURCE_MACRO ? trim($this->getInput('source_macro', '')) : '';
		}
		else {
			$tp['source'] = CTopologyRulePrototype::SOURCE_MACRO;
			$tp['source_macro'] = '';
		}

		$tp['name_template'] = trim($this->getInput('name_template', ''));
		$tp['key_template'] = trim($this->getInput('key_template', ''));

		$list = (new CUrl('zabbix.php'))
			->setArgument('action', 'topologyprototype.list')
			->setArgument('context', $this->getInput('context'))
			->setArgument('parent_discoveryid', $this->getInput('parent_discoveryid'));

		if ($this->hasInput('topology_prototypeid')) {
			$tp['topology_prototypeid'] = $this->getInput('topology_prototypeid');
			$result = API::TopologyPrototype()->update([$tp]);
			$ok = _('Topology prototype updated');
			$fail = _('Cannot update topology prototype');
		}
		else {
			$tp['itemid'] = $this->getInput('parent_discoveryid');
			$result = API::TopologyPrototype()->create([$tp]);
			$ok = _('Topology prototype created');
			$fail = _('Cannot create topology prototype');
		}

		if ($result) {
			$response = new CControllerResponseRedirect($list);
			CMessageHelper::setSuccessTitle($ok);
		}
		else {
			$response = new CControllerResponseRedirect((new CUrl('zabbix.php'))
				->setArgument('action', 'topologyprototype.edit')
				->setArgument('context', $this->getInput('context'))
				->setArgument('parent_discoveryid', $this->getInput('parent_discoveryid'))
				->setArgument('topology_prototypeid', $this->getInput('topology_prototypeid', null))
				->setArgument('kind', $kind)
			);
			CMessageHelper::setErrorTitle($fail);
		}

		$this->setResponse($response);
	}
}
