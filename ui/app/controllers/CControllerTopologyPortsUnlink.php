<?php

class CControllerTopologyPortsUnlink extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}
	protected function checkInput(): bool { return $this->validateJsonInput(['id' => 'required|id', 'dst_id' => 'required|id']); }
	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }
	protected function doAction() {
		try {
			// task 235 (API §6.3, model §9.1 F-3): the active link with both Ports as its ends, by `topologylink.get`; a superseded link stays
			$a = (string) $this->getInput('id');
			$b = (string) $this->getInput('dst_id');
			$ids = [];

			foreach (API::TopologyLink()->get(['portids' => [$a, $b], 'active' => true, 'output' => ['linkid', 'type', 'src_portid', 'dst_portid']]) as $link) {
				$ends = [(string) $link['src_portid'], (string) $link['dst_portid']];
				sort($ends);
				$want = [$a, $b];
				sort($want);

				if ($link['type'] === 'physical_link' && $ends === $want) {
					$ids[] = (string) $link['linkid'];
				}
			}

			if ($ids) {
				self::apiResult(API::TopologyLink()->delete($ids));
			}
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['error' => ['messages' => [$exception->getMessage()]]])]));
		}
	}
}
