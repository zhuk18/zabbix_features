<?php declare(strict_types = 0);
/*
** Zabbix topology: the values for "Create host" on the topology page (task 172, D54; model §10.3 "Create host"; FR-C O-17).
**/

/**
 * What the page needs to open the host form for a Device: the host name made valid from the system name (empty without one) and the hosts that may be this device (model §10.3, FR-C O-17, D242):
 * the user can read them, they have no Device, and they have an interface with one of the addresses of the Device ("address") or its system name as host name, visible name or inventory "Name"
 * ("name", by the name key). At most 5, those with the same address first. The Device is read by the rules of access spec §3: a Device that the user can't see gets the answer of one that does not
 * exist. The form itself is the standard host form of Data collection > Hosts.
 */
class CControllerTopologyHostForm extends CController {
	use CTopologyJsonInput;

	private const MAX_OFFERS = 5;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['id' => 'required|id']);
	}

	/** Create host needs Manage topology and the rights of host.create (the form checks the groups); not for a Guest. */
	protected function checkPermissions(): bool {
		return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY) && (CWebUser::getType() == USER_TYPE_SUPER_ADMIN
			|| ($this->checkAccess(CRoleHelper::ACTIONS_MANAGE_TOPOLOGY) && $this->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS)));
	}

	protected function doAction(): void {
		$id = (string) $this->getInput('id');
		$visibility = new CTopologyVisibility(CWebUser::$data);
		$flags = $visibility->devices([$id]);
		$device = (new CTopologyReader($visibility))->deviceObjects($flags)[$id] ?? null;
		$sysname = $device === null ? '' : $device['sysname'];
		$offers = [];

		// a Device with an association, also with one that the user can't see, gets no offer
		if ($device !== null && $flags[$id]['represented_hostid'] === null && $flags[$id]['represented_proxyid'] === null) {
			// a user who can't read the host of the Device sees only what the readable reporters heard: no line without a source (the Device's own management address)
			$restricted = !$visibility->isSuper() && !$flags[$id]['host_readable'] && !$flags[$id]['manual'];
			$offers = self::offers(self::hostsByAddress($id, $restricted), self::hostsByName($sysname));
		}

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode(
			['name' => CTopologyPrototype::hostNameFromSysname($sysname), 'existing' => $offers],
			JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE
		)]));
	}

	/** @return array  hostid => visible name, of the hosts that the user can read and that have an interface with an address of the Device */
	private static function hostsByAddress(string $deviceid, bool $restricted): array {
		$addresses = [];

		foreach (CTopologyPrototype::getAddresses($deviceid)['addresses'] as $line) {
			if (!$line['link_local'] && (!$restricted || $line['sources'])) {
				$addresses[$line['address']] = $line['family'];
			}
		}

		if (!$addresses) {
			return [];
		}

		$options = ['output' => ['ip'], 'selectHosts' => ['hostid', 'name']];
		$interfaces = API::HostInterface()->get($options + ['filter' => ['ip' => array_keys($addresses)]]);

		// an IPv6 address of an interface is stored as typed: compare the normal forms
		if (in_array(6, $addresses, true)) {
			$interfaces = array_merge($interfaces, API::HostInterface()->get($options + ['search' => ['ip' => ':']]));
		}

		$hosts = [];

		foreach ($interfaces as $interface) {
			if (array_key_exists($interface['ip'], $addresses) || array_key_exists((string) CTopologyAddress::ipText($interface['ip']), $addresses)) {
				foreach ($interface['hosts'] as $host) {
					$hosts[(string) $host['hostid']] = (string) $host['name'];
				}
			}
		}

		return $hosts;
	}

	/** @return array  hostid => visible name, of the hosts that the user can read and whose host name, visible name or inventory "Name" has the name key of the system name */
	private static function hostsByName(string $sysname): array {
		$key = CTopologyAddress::nameKey($sysname);

		if ($key === '') {
			return [];
		}

		// a name key is the beginning of the name that it comes from: search by the beginning, then compare the keys
		$options = ['output' => ['hostid', 'host', 'name'], 'selectInventory' => ['name'], 'startSearch' => true, 'preservekeys' => true];
		$found = API::Host()->get($options + ['search' => ['host' => $key, 'name' => $key], 'searchByAny' => true])
			+ API::Host()->get($options + ['searchInventory' => ['name' => $key]]);
		$hosts = [];

		foreach ($found as $hostid => $host) {
			foreach ([$host['host'], $host['name'], $host['inventory']['name'] ?? ''] as $name) {
				if (CTopologyAddress::nameKey((string) $name) === $key) {
					$hosts[(string) $hostid] = (string) $host['name'];
					break;
				}
			}
		}

		return $hosts;
	}

	/** The hosts without a Device: those with the same address first, each group by name. */
	private static function offers(array $by_address, array $by_name): array {
		$hostids = array_keys($by_address + $by_name);

		if (!$hostids) {
			return [];
		}

		$taken = [];
		$result_set = DBselect('SELECT t.host_ref FROM topo_nodes d JOIN topo_nodes t ON t.id=d.represented_by_node_id'.
			' WHERE d.type='.zbx_dbstr('device').' AND t.type='.zbx_dbstr('host').' AND '.dbConditionInt('t.host_ref', $hostids));

		while ($row = DBfetch($result_set)) {
			$taken[(string) $row['host_ref']] = true;
		}

		natcasesort($by_address);
		natcasesort($by_name);
		$offers = [];

		foreach (['address' => $by_address, 'name' => array_diff_key($by_name, $by_address)] as $reason => $hosts) {
			foreach (array_diff_key($hosts, $taken) as $hostid => $name) {
				$offers[] = ['hostid' => (string) $hostid, 'name' => $name, 'reason' => $reason];
			}
		}

		return array_slice($offers, 0, self::MAX_OFFERS);
	}
}
