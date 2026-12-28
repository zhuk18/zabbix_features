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
 * Create or update a topology prototype from its modal window: the API does the validation.
 */
class CControllerTopologyPrototypeSave extends CController {

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'context' =>				'required|in host,template',
			'parent_discoveryid' =>		'required|db items.itemid',
			'topology_prototypeid' =>	'db topology_prototype.topology_prototypeid',
			'neighbors' =>					'in '.CTopologyRulePrototype::NEIGHBORS_OFF.','.CTopologyRulePrototype::NEIGHBORS_ON,
			'discover' =>				'in '.CTopologyRulePrototype::DISCOVER.','.CTopologyRulePrototype::NO_DISCOVER,
			'description' =>			'db topology_prototype.description'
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
		return $this->getInput('context') === 'host'
			? $this->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS)
			: $this->checkAccess(CRoleHelper::UI_CONFIGURATION_TEMPLATES);
	}

	protected function doAction(): void {
		// the window sends the boxes "Neighbors" and "Discover" only when they are ticked
		$tp = [
			'neighbors' => (int) $this->getInput('neighbors', CTopologyRulePrototype::NEIGHBORS_OFF),
			'discover' => (int) $this->getInput('discover', CTopologyRulePrototype::NO_DISCOVER)
		];

		// a read-only description of an inherited prototype is the stored one, which the API accepts
		if ($this->hasInput('description')) {
			$tp['description'] = $this->getInput('description');
		}

		if ($this->hasInput('topology_prototypeid')) {
			$tp['topology_prototypeid'] = $this->getInput('topology_prototypeid');
			$result = API::TopologyPrototype()->update([$tp]);
			$ok = _('Topology prototype updated');
			$fail = _('Cannot update topology prototype');
			$action = 'update';
		}
		else {
			$tp['itemid'] = $this->getInput('parent_discoveryid');
			$result = API::TopologyPrototype()->create([$tp]);
			$ok = _('Topology prototype created');
			$fail = _('Cannot create topology prototype');
			$action = 'create';
		}

		if ($result) {
			$output = ['success' => ['title' => $ok, 'action' => $action]];

			if ($messages = get_and_clear_messages()) {
				$output['success']['messages'] = array_column($messages, 'message');
			}
		}
		else {
			$output = ['error' => ['title' => $fail, 'messages' => array_column(get_and_clear_messages(), 'message')]];
		}

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode($output)]));
	}
}
