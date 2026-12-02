<?php

/**
 * GET topology.links.superseded?id=<node id> (topology-1-model.md 2.138 §12.3 "Superseded links"; FR-C V-5 item 2): the superseded links of the selected node, for the graph to draw them faded in
 * the context of the selection, with the node at the other end of each (the graph data has no superseded link, §12.1). The node is a Host, a Proxy or a Device: for a Host the links of its Device.
 * Read only. Every text in the answer comes from the network and is escaped where it is rendered (§13); the answer is encoded as the other topology answers are.
 */
class CControllerTopologySupersededGet extends CController {

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput(['id' => 'required|id']);
		if (!$ret) {
			$this->setResponse(new CControllerResponseFatal());
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY);
	}

	protected function doAction() {
		$this->setResponse(new CControllerResponseData(['main_block' => json_encode(CTopologyPrototype::getSupersededContext((string) $this->getInput('id')),
			JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE)]));
	}
}
