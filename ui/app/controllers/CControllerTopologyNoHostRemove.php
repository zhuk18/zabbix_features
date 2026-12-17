<?php

/** The action of the Device panel that removes the operator decision `no_host` without creating a host (D115): the next cycle of the crawl may create the host. */
class CControllerTopologyNoHostRemove extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}
	protected function checkInput(): bool { return $this->validateJsonInput(['id' => 'required|id']); }
	// Manage topology and a Device that the user may change (the rule of the Device writes)
	protected function checkPermissions(): bool {
		if (CWebUser::isGuest() || !$this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY)) {
			return false;
		}
		if (CWebUser::getType() == USER_TYPE_SUPER_ADMIN) {
			return true;
		}
		$devices = (new CTopologyVisibility(CWebUser::$data))->devices([$this->getInput('id')]);

		return $this->checkAccess(CRoleHelper::ACTIONS_MANAGE_TOPOLOGY) && ($devices[$this->getInput('id')]['editable'] ?? false);
	}
	protected function doAction() {
		try {
			CTopologyRunRow::guard(fn () => CTopologyPrototype::removeNoHost($this->getInput('id')));
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['error' => ['messages' => [$exception->getMessage()]]])]));
		}
	}
}
