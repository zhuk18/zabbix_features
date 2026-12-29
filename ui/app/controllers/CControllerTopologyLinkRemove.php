<?php

/**
 * POST topology.link.remove — remove a manual link by id, either type. A discovered link is not deleted: its neighbor is
 * disabled (model §9.1, §9.3).
 */
class CControllerTopologyLinkRemove extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['id' => 'required|id']);
	}

	protected function checkPermissions(): bool {
		return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY);
	}

	protected function doAction() {
		try {
			// task 234 (API §6.3): the page writes through `topologylink.delete`
			self::apiResult(API::TopologyLink()->delete([$this->getInput('id')]));
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
