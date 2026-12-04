<?php declare(strict_types = 0);
/*
** Zabbix topology: the values for "Create host" on the topology page (task 172, D54; model §10.3 "Create host"; FR-C O-17).
**/

/**
 * What the page needs to open the host form for a Device: the host name made valid from the system name (empty without one) and, when an address is given, the hosts that the user can read
 * and that already have it (the menu then offers "Associate with <host>"). The address is optional; the form itself is the standard host form of Data collection > Hosts.
 */
class CControllerTopologyHostForm extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['id' => 'required|id', 'address' => 'string']);
	}

	/** Create host needs Manage topology and the rights of host.create (the form checks the groups); not for a Guest. */
	protected function checkPermissions(): bool {
		return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY) && (CWebUser::getType() == USER_TYPE_SUPER_ADMIN
			|| ($this->checkAccess(CRoleHelper::ACTIONS_MANAGE_TOPOLOGY) && $this->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS)));
	}

	protected function doAction(): void {
		$device = DBfetch(DBselect('SELECT attrs FROM topo_nodes WHERE type='.zbx_dbstr('device').' AND id='.zbx_dbstr($this->getInput('id'))));
		$sysname = $device ? (string) ((json_decode((string) $device['attrs'], true) ?: [])['sysname'] ?? '') : '';
		$name = trim((string) preg_replace('/[^0-9a-zA-Z_. -]/', '-', $sysname), ' -.');
		$existing = [];

		$address = (string) $this->getInput('address', '');
		if ($address !== '') {
			foreach (API::HostInterface()->get(['output' => ['hostid'], 'filter' => ['ip' => $address], 'selectHosts' => ['hostid', 'name']]) as $interface) {
				foreach ($interface['hosts'] as $host) {
					$existing[$host['hostid']] = ['hostid' => (string) $host['hostid'], 'name' => (string) $host['name']];
				}
			}
		}

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['name' => $name, 'existing' => array_values($existing)],
			JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE
		)]));
	}
}
