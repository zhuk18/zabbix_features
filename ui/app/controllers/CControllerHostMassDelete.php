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


class CControllerHostMassDelete extends CController {

	protected function checkInput(): bool {
		$fields = [
			'hostids' => 'required|array_db hosts.hostid'
		];

		$ret = $this->validateInput($fields);

		if (!$ret) {
			$this->setResponse(
				new CControllerResponseData(['main_block' => json_encode([
					'error' => [
						'title' => CMessageHelper::getTitle(),
						'messages' => array_column(get_and_clear_messages(), 'message')
					]
				])])
			);
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		return $this->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS);
	}

	protected function doAction(): void {
		$output = [];
		$hostids = $this->getInput('hostids');
		$hosts_count = count($hostids);
		$result = API::Host()->delete($hostids);

		if (!$result) {
			$hostids = API::Host()->get([
				'output' => [],
				'hostids' => $hostids,
				'editable' => true
			]);

			$output['keepids'] = array_column($hostids, 'hostid');
		}

		if ($result) {
			$success = ['title' => _n('Host deleted', 'Hosts deleted', $hosts_count)];

			// D142 item 3: a warning (the topology could not record the deletion of a host: D140 item 3) is a warning box of its own, not a line of the "Host deleted" box
			$messages = get_and_clear_messages();
			$warnings = array_filter($messages, static fn (array $message): bool => ($message['type'] ?? null) === CMessageHelper::MESSAGE_TYPE_WARNING);
			$messages = array_filter($messages, static fn (array $message): bool => ($message['type'] ?? null) !== CMessageHelper::MESSAGE_TYPE_WARNING);

			if ($messages) {
				$success['messages'] = array_column($messages, 'message');
			}

			if ($warnings) {
				$output['warning'] = ['title' => implode(' ', array_column($warnings, 'message'))];
			}

			$success['action'] = 'delete';
			$output['success'] = $success;
		}
		else {
			CMessageHelper::setErrorTitle(_n('Cannot delete host', 'Cannot delete hosts', $hosts_count));

			$output['error'] = [
				'title' => CMessageHelper::getTitle(),
				'messages' => array_column(get_and_clear_messages(), 'message')
			];
		}

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode($output)]));
	}
}
