<?php

/**
 * POST topology.link.convert — convert a MANUAL link in place (same edge id), topology-1-model.md "Manual links" (creation):
 * far_port_id turns a device_link into a physical_link, keep_port_id turns a physical_link into a device_link.
 */
class CControllerTopologyLinkConvert extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['id' => 'required|id', 'far_port_id' => 'id', 'keep_port_id' => 'id']);
	}

	protected function checkPermissions(): bool {
		return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY);
	}

	protected function doAction() {
		try {
			// task 234 (API §6.3): the page writes through `topologylink.update`: dst_portid the far Port (to physical_link), or 0 with keep_portid (to device_link)
			$row = ['linkid' => $this->getInput('id'), 'dst_portid' => $this->hasInput('far_port_id') ? $this->getInput('far_port_id') : '0'];

			if ($this->hasInput('keep_port_id')) {
				$row['keep_portid'] = $this->getInput('keep_port_id');
			}

			self::apiResult(API::TopologyLink()->update([$row]));
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
