<?php

/** The checkbox "Exclude from network discovery" of the Device panel, on (D213, D140 item 3, model §10.3): writes the operator decision `no_host` of a Device with a natural key, no host and no record. */
class CControllerTopologyNoHostAdd extends CController {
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
			// through `topologydevice.denyhost`, as the API client does
			if (API::TopologyDevice()->denyhost(['deviceids' => [$this->getInput('id')]]) === false) {
				throw new Exception(implode(' ', array_column(get_and_clear_messages(), 'message')));
			}

			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['error' => ['messages' => [$exception->getMessage()]]])]));
		}
	}
}
