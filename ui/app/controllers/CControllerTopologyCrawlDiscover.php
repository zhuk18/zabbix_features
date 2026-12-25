<?php

/**
 * POST topology.crawl.discover — "Discover" of the dialog (UI §12.12, D150, task 055): the start host if it is new, the rule, its action and the start, through the API in one step; an error of any
 * call undoes the calls before it (CTopologyCrawlSetup). Answers {result: {...}} or {error: {messages}}.
 */
class CControllerTopologyCrawlDiscover extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput([
			'start_hostid' => 'string', 'start_ip' => 'string', 'snmp_version' => 'in 1,2,3', 'snmp_community' => 'string', 'snmp_securityname' => 'string', 'snmp_securitylevel' => 'in 0,1,2',
			'snmp_authprotocol' => 'string', 'snmp_authpassphrase' => 'string', 'snmp_privprotocol' => 'string', 'snmp_privpassphrase' => 'string', 'snmp_contextname' => 'string',
			'subnets' => 'required|string', 'groupid' => 'required|string', 'templateid' => 'string'
		]);
	}

	protected function checkPermissions(): bool {
		return $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY) && CTopologyCrawlSetup::mayDiscover($this);
	}

	protected function doAction() {
		try {
			$result = (new CTopologyCrawlSetup())->discover($this->getInputAll());
			$body = ['result' => $result + ['rule_url' => CTopologyCrawlState::ruleUrl($result['name']), 'action_url' => CTopologyCrawlState::actionUrl($result['name'])]];
		}
		catch (Exception $exception) {
			$body = ['error' => ['messages' => [$exception->getMessage()]]];
		}

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode($body, JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE)]));
	}
}
