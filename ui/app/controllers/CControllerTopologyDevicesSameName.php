<?php

/**
 * POST topology.devices.samename {name} — the question of the create form (model 2.193 §9.7, D147 item 6): the manual Devices that the user can see and whose name key equals the name. Nothing is
 * written. The form asks "A device named <name> already exists. Create another one?" when the list is not empty; the API (`topologydevice.create`) does not ask.
 */
class CControllerTopologyDevicesSameName extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['name' => 'required|string']);
	}

	// the permission of the create form
	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	protected function doAction() {
		$visibility = new CTopologyVisibility(CWebUser::$data);
		$existing = CTopologyPrototype::findManualSameName((string) $this->getInput('name'),
			static fn (array $ids): array => array_map('strval', array_keys($visibility->devices($ids)))
		);

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['existing' => $existing],
			JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE)]));
	}
}
