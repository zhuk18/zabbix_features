<?php

/**
 * POST /topo/ingest/run (topology-1-model.md "API") — requests a run: it records the request in the run row, and the topology processor of the server executes it. Nothing is run here.
 *
 * The page is for Super admins; the button also needs the role action "Manage topology" (D218).
 */
class CControllerTopologyIngestRun extends CController {
	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool { return true; }
	protected function checkPermissions(): bool { return CWebUser::getType() == USER_TYPE_SUPER_ADMIN && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY)
		&& $this->checkAccess(CRoleHelper::ACTIONS_MANAGE_TOPOLOGY); }

	protected function doAction() {
		try {
			// the UI only requests a run (model §6.1, FR-0 decision 7): the topology processor of the server takes it
			$requested_at = CTopologyRunRow::request();
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['status' => 'requested', 'requested_at' => $requested_at])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
