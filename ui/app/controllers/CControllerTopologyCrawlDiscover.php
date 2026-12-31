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
 * POST topology.crawl.discover — "Discover" of the dialog (UI spec §12.12, D250): the discovery rule, its action and the start, through the API in one step; an error of any call undoes the calls
 * before it (CTopologyCrawlSetup). The values are checked by the API. Answers {success: {...}} or {error: {messages}}.
 */
class CControllerTopologyCrawlDiscover extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput([
			'discovery_by' => 'in '.ZBX_DISCOVERY_BY_SERVER.','.ZBX_DISCOVERY_BY_PROXY, 'proxyid' => 'string', 'iprange' => 'string',
			'snmp_version' => 'required|in 1,2,3', 'snmp_community' => 'string', 'snmp_contextname' => 'string', 'snmp_securityname' => 'string', 'snmp_securitylevel' => 'in 0,1,2',
			'snmp_authprotocol' => 'string', 'snmp_authpassphrase' => 'string', 'snmp_privprotocol' => 'string', 'snmp_privpassphrase' => 'string',
			'groupid' => 'string', 'templateid' => 'string'
		]);
	}

	protected function checkPermissions(): bool {
		return $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY) && CTopologyCrawlSetup::mayDiscover();
	}

	protected function doAction() {
		try {
			$result = (new CTopologyCrawlSetup())->discover($this->getInputAll());
			$body = ['success' => [
				'title' => $result['existing_delay'] === null
					? _('Network discovery is started.')
					: _s('Discovery rule updated. The next scan is within %1$s.', $result['existing_delay']),
				'rule_url' => (new CUrl('zabbix.php'))
					->setArgument('action', 'discovery.list')
					->setArgument('filter_name', $result['name'])
					->setArgument('filter_set', '1')
					->getUrl(),
				'action_url' => (new CUrl('zabbix.php'))
					->setArgument('action', 'action.list')
					->setArgument('eventsource', EVENT_SOURCE_DISCOVERY)
					->setArgument('filter_name', $result['name'])
					->setArgument('filter_set', '1')
					->getUrl()
			]];
		}
		catch (Exception $exception) {
			$body = ['error' => ['messages' => [$exception->getMessage()]]];
		}

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode($body, JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE)]));
	}
}
