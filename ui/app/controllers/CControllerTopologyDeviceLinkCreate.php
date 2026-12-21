<?php

/**
 * POST topology.devicelink.create — a manual device-level link from a local Port to a Device whose port is not chosen
 * (topology-1-model.md "Manual links": creation). Same permission as a manual port-to-port link.
 */
class CControllerTopologyDeviceLinkCreate extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['port_id' => 'required|id', 'device_id' => 'required|id']);
	}

	protected function checkPermissions(): bool {
		return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY);
	}

	protected function doAction() {
		try {
			// task 234 (API §6.3): the page writes through `topologylink.create` with the Device as the far end
			$edge_id = self::apiResult(API::TopologyLink()->create([['src_portid' => $this->getInput('port_id'), 'dst_deviceid' => $this->getInput('device_id')]]))['linkids'][0];
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true, 'edge_id' => $edge_id])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
