<?php

/**
 * GET topology.crawl.state — the state block of the page (UI §12.12): the topology rules with their state, the hosts they made and the counts by reason (CTopologyCrawlState). It disables a rule
 * of "Keep discovering" off when a run after its last "Discover" took no target.
 */
class CControllerTopologyCrawlState extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput([]);
	}

	protected function checkPermissions(): bool {
		return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY) && CWebUser::getType() >= USER_TYPE_ZABBIX_ADMIN;
	}

	protected function doAction() {
		$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['rules' => CTopologyCrawlState::read()],
			JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE)]));
	}
}
