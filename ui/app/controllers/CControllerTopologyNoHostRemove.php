<?php

/** The checkbox "Exclude from network discovery" of the Device panel, off (D213): removes the operator decision `no_host` without creating a host (D115): the next cycle of the crawl may create the host. */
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
			// task 232 (D133 item 4): through `topologydevice.allowhost`, as the API client does
			if (API::TopologyDevice()->allowhost(['deviceids' => [$this->getInput('id')]]) === false) {
				throw new Exception(implode(' ', array_column(get_and_clear_messages(), 'message')));
			}

			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['error' => ['messages' => [$exception->getMessage()]]])]));
		}
	}
}
