<?php

/**
 * POST topology.manual.keep — "keep manual" for one hidden neighbor of a manual link
 * (topology-1-model.md "Operator actions": keep manual): appends {device_id, remote_key, at, by} to the link's shadow_ack.
 * Idempotent: the same device twice is one entry.
 */
class CControllerTopologyManualKeep extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		// POST with a JSON body that carries the page's CSRF token (_csrf_token, the one for the `topology` section):
		// a GET, a cross-site form or a text/plain fetch does not have it and is rejected by CController.
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['edge_id' => 'required|id', 'device_id' => 'required|id']);
	}

	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	protected function doAction() {
		try {
			// task 234 (API §6.3): the page writes through `topologylink.keep`
			self::apiResult(API::TopologyLink()->keep(['linkid' => $this->getInput('edge_id'), 'deviceids' => [$this->getInput('device_id')]]));

			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
