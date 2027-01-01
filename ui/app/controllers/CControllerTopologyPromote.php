<?php

class CControllerTopologyPromote extends CController {
	use CTopologyJsonInput;
	use CTopologyPagePermissions;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}	
	protected function checkInput(): bool {
		return $this->validateJsonInput([
			'id' => 'required|id',
			'target_type' => 'required|string',
			'target_id' => 'required|id'
		]);
	}
	// the Super admin of the page may promote to a host and to a proxy (topology-5-access-control.md §4)
	protected function checkPermissions(): bool {
		return $this->mayChangeTopology();
	}
	protected function doAction() {
		try {
			CTopologyRunRow::guard(fn () => CTopologyPrototype::promote($this->getInput('id'), $this->getInput('target_type'),
				$this->getInput('target_id')));
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}