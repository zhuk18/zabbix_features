<?php

/**
 * POST topology.ports.delete {id} — delete a manual port (§9.7); a port with a link and a discovered port are refused.
 */
class CControllerTopologyPortsDelete extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['id' => 'required|id']);
	}

	// the same permission as manual link editing
	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	protected function doAction() {
		try {
			// task 234 (API §6.2): the page writes through `topologyport.delete`
			$deleted = API::TopologyPort()->delete([$this->getInput('id')]);

			if ($deleted === false) {
				throw new Exception(implode(' ', array_column(get_and_clear_messages(), 'message')));
			}

			$result = ['deleted' => (int) $this->getInput('id')];

			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true] + $result)]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
