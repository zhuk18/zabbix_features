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
 * topology.crawl.options — the dialog "Discover network" (UI spec §12.12, D250, D251), a popup of every page. With "hostid" it starts with the values of the host (D251), read through the API of
 * the user. Nothing is written.
 */
class CControllerTopologyCrawlOptions extends CController {

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput(['hostid' => 'db hosts.hostid']);

		if (!$ret) {
			$this->setResponse((new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => array_column(get_and_clear_messages(), 'message')]
			])]))->disableView());
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		return $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY) && CTopologyCrawlSetup::mayDiscover();
	}

	protected function doAction() {
		$values = [
			'discovery_by' => ZBX_DISCOVERY_BY_SERVER,
			'proxyid' => '0',
			'iprange' => '',
			'snmp_version' => (string) SNMP_V2C,
			'snmp_community' => 'public',
			'snmp_contextname' => '',
			'snmp_securityname' => '',
			'snmp_securitylevel' => (string) ITEM_SNMPV3_SECURITYLEVEL_NOAUTHNOPRIV,
			'snmp_authprotocol' => (string) ITEM_SNMPV3_AUTHPROTOCOL_MD5,
			'snmp_authpassphrase' => '',
			'snmp_privprotocol' => (string) ITEM_SNMPV3_PRIVPROTOCOL_DES,
			'snmp_privpassphrase' => '',
			'groupid' => '',
			'macro_fields' => []
		];

		if ($this->hasInput('hostid')) {
			try {
				$values = CTopologyCrawlSetup::hostValues($this->getInput('hostid')) + $values;
			}
			catch (Exception $exception) {
				$this->setResponse((new CControllerResponseData(['main_block' => json_encode([
					'error' => ['messages' => [$exception->getMessage()]]
				])]))->disableView());

				return;
			}
		}

		$templates = API::Template()->get(['output' => ['templateid', 'name']]) ?: [];
		CArrayHelper::sort($templates, ['name']);
		$values['templateid'] = '';

		foreach ($templates as $template) {
			if ($template['name'] === CTopologyCrawlSetup::TEMPLATE_NAME) {
				$values['templateid'] = $template['templateid'];
			}
		}

		$groups = API::HostGroup()->get(['output' => ['groupid', 'name'], 'editable' => true]) ?: [];
		CArrayHelper::sort($groups, ['name']);

		$this->setResponse(new CControllerResponseData([
			'values' => $values,
			'ms_proxy' => $values['proxyid'] != 0 ? [CProxyHelper::resolveProxyOption($values['proxyid'])] : [],
			'groups' => array_column($groups, 'name', 'groupid'),
			'templates' => array_column($templates, 'name', 'templateid'),
			'user' => ['debug_mode' => $this->getDebugMode()]
		]));
	}
}
