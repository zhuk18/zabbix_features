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
 * Administration > General > Topology (topology-11-ui.md §12.14).
 */
class CControllerTopologyConfigEdit extends CController {

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		return true;
	}

	protected function checkPermissions(): bool {
		return $this->checkAccess(CRoleHelper::UI_ADMINISTRATION_GENERAL);
	}

	protected function doAction(): void {
		$default_values = [
			CSettingsHelper::TOPOLOGY_LINK_STALE_PERIOD =>
				CSettingsSchema::getDefault(CSettingsHelper::TOPOLOGY_LINK_STALE_PERIOD),
			CSettingsHelper::TOPOLOGY_MAX_PORT_NEIGHBORS =>
				CSettingsSchema::getDefault(CSettingsHelper::TOPOLOGY_MAX_PORT_NEIGHBORS)
		];
		$data = [];

		foreach ($default_values as $key => $default_value) {
			$data[$key] = CSettingsHelper::get($key);
		}

		$data['js_validation_rules'] = (new CFormValidator(CControllerTopologyConfigUpdate::getValidationRules()))
			->getRules();
		$data['default_values'] = $default_values;

		$response = new CControllerResponseData($data);
		$response->setTitle(_('Configuration of topology'));
		$this->setResponse($response);
	}
}
