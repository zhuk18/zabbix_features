<?php

/**
 * POST topology.junction.convert {name, parts: [{port_id, device_ids: []}]} — "Convert to device" on a Junction (FR-0 Later 18, D146, UI §12.6): a manual switch Device, a manual link from each
 * anchor Port, "Keep manual" for each Device behind the Port. Answers {success, device_id, links}.
 */
class CControllerTopologyJunctionConvert extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['name' => 'required|string', 'parts' => 'required|array']);
	}

	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	protected function doAction() {
		try {
			$result = (new CTopologyJunctionConvert())->convert($this->getInput('name'), $this->getInput('parts'));

			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true] + $result)]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
