<?php

/**
 * POST topology.manual.accept — "accept discovery" for a manual link contradicted by discovery, or for several (`edge_ids`) in one call
 * (topology-1-model.md §9.6, 2.131; FR-C O-3): under the run lock the manual links are deleted and a partial run of the reporters of their ends
 * and of their hidden neighbors reconciles at once (CTopologyPrototype::acceptDiscoveryNow); the answer tells, for each manual link, `made`, `revived`
 * or `none` with the reason. With a `none` a full run is requested (the UI does not execute it, §6.1) and the answer has `run`. Was: delete and request a run.
 */
class CControllerTopologyManualAccept extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		// POST with a JSON body that carries the page's CSRF token (_csrf_token, the one for the `topology` section):
		// a GET, a cross-site form or a text/plain fetch does not have it and is rejected by CController.
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['edge_id' => 'id', 'edge_ids' => 'array_id']) && ($this->hasInput('edge_id') || $this->getInput('edge_ids', []) !== []);
	}

	// The same permission as editing a manual link today (ports.link / ports.unlink).
	protected function checkPermissions(): bool { return !CWebUser::isGuest(); }

	protected function doAction() {
		$edge_ids = $this->getInput('edge_ids', []);
		if ($this->hasInput('edge_id')) {
			array_unshift($edge_ids, $this->getInput('edge_id'));
		}

		try {
			$answer = CTopologyRun::guard(fn () => CTopologyPrototype::acceptDiscoveryNow($edge_ids));
			$answer['success'] = true;
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode($answer)]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
