<?php

class CControllerTopologyDepromote extends CController {
	use CTopologyJsonInput;
	use CTopologyPagePermissions;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}
	protected function checkInput(): bool { return $this->validateJsonInput(['id' => 'required|id']); }
	protected function checkPermissions(): bool {
		return $this->mayChangeTopology();
	}
	protected function doAction() {
		try {
			CTopologyRunRow::guard(fn () => CTopologyPrototype::depromote($this->getInput('id')));
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['error' => ['messages' => [$exception->getMessage()]]])]));
		}
	}
}
