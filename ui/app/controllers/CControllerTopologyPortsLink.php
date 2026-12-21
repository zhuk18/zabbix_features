<?php

class CControllerTopologyPortsLink extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}
	protected function checkInput(): bool { return $this->validateJsonInput(['id' => 'required|id', 'dst_id' => 'required|id']); }
	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }
	protected function doAction() {
		try {
			// task 234 (API §6.3): the page writes through `topologylink.create`
			$edge_id = self::apiResult(API::TopologyLink()->create([['src_portid' => $this->getInput('id'), 'dst_portid' => $this->getInput('dst_id')]]))['linkids'][0];
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true, 'edge_id' => $edge_id])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
