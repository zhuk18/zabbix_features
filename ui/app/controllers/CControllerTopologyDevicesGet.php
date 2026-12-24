<?php

class CControllerTopologyDevicesGet extends CController {
	use CTopologyJsonInput;

    protected function init() {
		$this->disableCsrfValidation();
	}
	protected function checkInput(): bool {
		return $this->validateJsonInput([
			// topology-1-model.md §12.1 "View scope": the Hosts of the groups and the focus host are the start nodes, together.
			'groupids' => 'array_id',
			'hostid' => 'id',
			'hops' => 'int32',
			'duplicates' => 'in 0,1',
			// 2.80 (§12.1): the manual Devices that the operator created in this view stay in a scoped view until the filter is applied
			'include' => 'array_id',
			// 2.100 (§12.1 "Find a device"): the Host without a Host node that the operator chose in the search (a transient node)
			'include_hostids' => 'array_id'
		]);
	}
	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }
	protected function doAction() {
		$groupids = $this->getInput('groupids', []);
		$hostid = (string) $this->getInput('hostid', '');
		// Depth: absent = no limit (§12.1); otherwise 1-6, the values of the page's Depth select.
		$hops = $this->hasInput('hops') ? min(6, max(1, (int) $this->getInput('hops'))) : null;

		$graph = CTopologyPrototype::getGraph($groupids, $hostid, $hops, (int) $this->getInput('duplicates', 0) === 1, $this->getInput('include', []), $this->getInput('include_hostids', []));
		$this->markNoHostRights($graph['devices']);

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode($graph,
			JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE
		)]));
	}

	/**
	 * D213: may the user change "Exclude from network discovery" of a Device: the rights that `topologydevice.denyhost` and `.allowhost` check (Manage topology and write rights on the Device).
	 */
	private function markNoHostRights(array &$devices): void {
		$ids = [];

		foreach ($devices as $device) {
			if (array_key_exists('no_host', $device) || !empty($device['can_deny_host'])) {
				$ids[] = (string) $device['id'];
			}
		}

		if (!$ids) {
			return;
		}

		// the API asks for the role action of every user; a Super Admin may write every Device
		$manage = $this->checkAccess(CRoleHelper::ACTIONS_MANAGE_TOPOLOGY);
		$super_admin = CWebUser::getType() == USER_TYPE_SUPER_ADMIN;
		$rights = !$manage || $super_admin ? [] : (new CTopologyVisibility(CWebUser::$data))->devices($ids);

		foreach ($devices as &$device) {
			if (array_key_exists('no_host', $device) || !empty($device['can_deny_host'])) {
				$device['nohost_editable'] = $manage && ($super_admin || ($rights[$device['id']]['editable'] ?? false));
			}
		}
		unset($device);
	}
}
