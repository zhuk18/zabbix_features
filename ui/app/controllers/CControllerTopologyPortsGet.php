<?php

class CControllerTopologyPortsGet extends CController {
	use CTopologyJsonInput;

    protected function init() {
		$this->disableCsrfValidation();
	}
	protected function checkInput(): bool { return $this->validateJsonInput(['id' => 'required|id']); }
	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }
	protected function doAction() { $this->setResponse(new CControllerResponseData(['main_block' => json_encode(['groups' => CTopologyPrototype::getPorts($this->getInput('id')), 'replaced' => CTopologyPrototype::getReplacedLinks((string) $this->getInput('id'))], JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE)])); }
}
