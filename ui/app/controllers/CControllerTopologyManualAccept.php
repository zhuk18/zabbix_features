<?php

/**
 * POST topology.manual.accept — "accept discovery" for a manual link contradicted by discovery, or for several (`edge_ids`) in one call (topology-1-model.md §9.6, 2.145; D42; FR-C O-3): under the run
 * lock the manual links are marked as accepted and a full run is requested (CTopologyPrototype::acceptDiscovery); the answer is `{linkids, run: {status, requested_at}}`. The next full run deletes
 * them and applies the rules. Was (2.131 to 2.144): the manual links were deleted and a partial run reconciled the reporters in the same request.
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
	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	protected function doAction() {
		$edge_ids = $this->getInput('edge_ids', []);
		if ($this->hasInput('edge_id')) {
			array_unshift($edge_ids, $this->getInput('edge_id'));
		}

		try {
			// task 234 (API §6.3): the page writes through `topologylink.acceptdiscovery`
			$answer = self::apiResult(API::TopologyLink()->acceptdiscovery(array_values($edge_ids)));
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
