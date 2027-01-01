<?php

class CControllerTopologyPortsGet extends CController {
	use CTopologyJsonInput;
	use CTopologyPagePermissions;

    protected function init() {
		$this->disableCsrfValidation();
	}
	protected function checkInput(): bool { return $this->validateJsonInput(['id' => 'required|id']); }
	protected function checkPermissions(): bool {
		return $this->mayReadTopologyPage();
	}
	protected function doAction() { $this->setResponse(new CControllerResponseData(['main_block' => json_encode(['groups' => CTopologyPrototype::getPorts($this->getInput('id'))], JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE)])); }
}
