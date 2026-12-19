<?php

/**
 * POST topology.ports.unbind {id} — clear the binding of a manual port to an interface (topology-1-model.md §9.7 "Bind to interface"); the port stays. Takes the run lock (FR-C O-14).
 */
class CControllerTopologyPortsUnbind extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['id' => 'required|id']);
	}

	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	protected function doAction() {
		try {
			// task 232 (API §6.2): through `topologyport.update` with `binding: null`
			if (API::TopologyPort()->update([['portid' => $this->getInput('id'), 'binding' => null]]) === false) {
				throw new Exception(implode(' ', array_column(get_and_clear_messages(), 'message')));
			}

			$result = ['id' => $this->getInput('id')];

			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true] + $result)]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['error' => ['messages' => [$exception->getMessage()]]])]));
		}
	}
}
