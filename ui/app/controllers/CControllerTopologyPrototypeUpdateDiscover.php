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
 * "Discover" of topology prototypes: the link in the list and the mass actions.
 */
class CControllerTopologyPrototypeUpdateDiscover extends CController {

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'context' =>				'required|in host,template',
			'topology_prototypeids' =>	'required|array_db topology_prototype.topology_prototypeid',
			'discover' =>				'required|in '.CTopologyRulePrototype::DISCOVER.','.CTopologyRulePrototype::NO_DISCOVER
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
		$ids = $this->getInput('topology_prototypeids');
		$discover = (int) $this->getInput('discover');
		$result = API::TopologyPrototype()->update(array_map(
			static fn($id) => ['topology_prototypeid' => $id, 'discover' => $discover], array_values($ids)
		));
		$ok = _n('Topology prototype updated', 'Topology prototypes updated', count($ids));
		$fail = _n('Cannot update topology prototype', 'Cannot update topology prototypes', count($ids));
		$action = 'update';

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
