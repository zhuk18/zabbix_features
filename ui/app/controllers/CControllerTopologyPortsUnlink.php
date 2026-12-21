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
			// task 234 (API §6.3): "Unlink" of two Ports = the links between them (get by the Ports) + `topologylink.delete`
			$a = zbx_dbstr($this->getInput('id'));
			$b = zbx_dbstr($this->getInput('dst_id'));
			$ids = [];
			$cursor = DBselect('SELECT id FROM topo_edges WHERE type='.zbx_dbstr('physical_link').' AND ((src_id='.$a.' AND dst_id='.$b.') OR (src_id='.$b.' AND dst_id='.$a.'))');

			while ($row = DBfetch($cursor, false)) {
				$ids[] = (string) $row['id'];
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
