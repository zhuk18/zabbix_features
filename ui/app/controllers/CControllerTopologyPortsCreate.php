<?php

/**
 * POST topology.ports.create {device_id, name, description?} — add a port to a manual Device (§9.7).
 */
class CControllerTopologyPortsCreate extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['device_id' => 'required|id', 'name' => 'required|string', 'description' => 'string']);
	}

	// the same permission as manual link editing
	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	protected function doAction() {
		try {
			// task 234 (API §6.2): the page writes through `topologyport.create`, as the API client does: one permission check, one audit record, the run lock of the method; the texts are those of the domain code
			$row = ['deviceid' => $this->getInput('device_id')] + array_intersect_key($this->getInputAll(), array_flip(['name', 'description']));
			$made = API::TopologyPort()->create([$row]);

			if ($made === false) {
				throw new Exception(implode(' ', array_column(get_and_clear_messages(), 'message')));
			}

			$id = (string) $made['portids'][0];
			$name = (string) ((json_decode((string) (DBfetch(DBselect('SELECT attrs FROM topo_nodes WHERE id='.zbx_dbstr($id)), false)['attrs'] ?? '{}'), true) ?: [])['name'] ?? '');
			$result = ['id' => $id, 'name' => $name];

			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true] + $result)]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
