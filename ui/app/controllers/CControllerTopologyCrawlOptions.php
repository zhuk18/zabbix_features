<?php

/**
 * GET topology.crawl.options — what the dialog "Discover network" offers (UI §12.12): the host groups the user may write to, the templates, "Topology by SNMP" as the default, and the hosts that
 * have that template (the start host is one of them) with the address of their SNMP interface. Nothing is written.
 */
class CControllerTopologyCrawlOptions extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput([]);
	}

	protected function checkPermissions(): bool {
		return $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY) && CTopologyCrawlSetup::mayDiscover($this);
	}

	protected function doAction() {
		$groups = API::HostGroup()->get(['output' => ['groupid', 'name'], 'editable' => true, 'sortfield' => 'name']) ?: [];
		$templates = API::Template()->get(['output' => ['templateid', 'name'], 'sortfield' => 'name']) ?: [];
		$default = null;

		foreach ($templates as $template) {
			if ($template['name'] === CTopologyCrawlSetup::TEMPLATE_NAME) {
				$default = $template['templateid'];
			}
		}

		$hosts = [];

		if ($default !== null) {
			$found = API::Host()->get(['output' => ['hostid', 'name'], 'templateids' => [$default], 'selectInterfaces' => ['ip', 'type', 'main'], 'filter' => ['status' => HOST_STATUS_MONITORED],
				'sortfield' => 'name', 'limit' => 500
			]) ?: [];

			foreach ($found as $host) {
				$address = '';

				foreach ($host['interfaces'] as $interface) {
					if ($interface['type'] == INTERFACE_TYPE_SNMP && ($address === '' || $interface['main'] == INTERFACE_PRIMARY)) {
						$address = $interface['ip'];
					}
				}

				$hosts[] = ['id' => $host['hostid'], 'name' => $host['name'], 'address' => $address, 'subnet' => CTopologyCrawlSetup::defaultSubnet($address)];
			}
		}

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
			'groups' => array_map(static fn (array $g): array => ['id' => $g['groupid'], 'name' => $g['name']], $groups),
			'templates' => array_map(static fn (array $t): array => ['id' => $t['templateid'], 'name' => $t['name']], $templates),
			'default_template' => $default,
			'hosts' => $hosts
		], JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE)]));
	}
}
