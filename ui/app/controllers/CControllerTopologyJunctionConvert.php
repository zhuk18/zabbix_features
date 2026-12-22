<?php

/**
 * POST topology.junction.convert {name, parts: [{port_id, device_ids: []}]} — "Convert to device" on a Junction (FR-0 Later 18, D146, UI §12.6): the page's call of `topologydevice.convertjunction` (all or nothing, in one transaction). Answers {success, device_id, links}.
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
			// one API method (D161): the page only calls it
			$parts = array_map(static fn (array $part): array => ['portid' => (string) ($part['port_id'] ?? ''), 'deviceids' => array_map('strval', (array) ($part['device_ids'] ?? []))], $this->getInput('parts'));
			$answer = self::apiResult(API::TopologyDevice()->convertjunction(['sysname' => $this->getInput('name'), 'parts' => $parts]));
			$result = ['device_id' => $answer['deviceids'][0], 'links' => $answer['linkids']];

			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true] + $result)]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}
