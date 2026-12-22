<?php

/**
 * POST topology.devices.delete {id} — Delete Device (topology-1-model.md §6.7.5; FR-C O-13, D162): the page's call of `topologydevice.delete`. A manual Device goes with its manual links.
 * With `preview` nothing is deleted: the answer is {manual_links: n}, the number that the confirmation names. The refusals come back as a message for the operator.
 */
class CControllerTopologyDevicesDelete extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		// POST with a JSON body that carries the page's CSRF token, like every other topology write endpoint
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['id' => 'required|id', 'preview' => 'in 1']);
	}

	// the same permission as manual link editing
	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	protected function doAction() {
		try {
			if ($this->hasInput('preview')) {
				$links = self::apiResult(API::TopologyLink()->get(['deviceids' => [$this->getInput('id')], 'manual' => true, 'output' => ['linkid']]));
				$result = ['manual_links' => count($links)];
			}
			else {
				self::apiResult(API::TopologyDevice()->delete([$this->getInput('id')]));
				$result = ['success' => true];
			}

			$this->setResponse(new CControllerResponseData(['main_block' => json_encode($result)]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
