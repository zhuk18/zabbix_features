<?php declare(strict_types = 0);
/*
** Zabbix topology: the inventory of a host for its side panel (FR-C V-30, D242).
**/

/**
 * GET topology.host.inventory {id: hostid} — where to go and which device it is: the filled fields Location, Site rack location, Model and Serial number A of a host that the user can read.
 * Read when the panel of the host opens: the graph has no query for it.
 */
class CControllerTopologyHostInventory extends CController {
	use CTopologyJsonInput;
	use CTopologyPagePermissions;

	private const FIELDS = ['location', 'site_rack', 'model', 'serialno_a'];

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['id' => 'required|id']);
	}

	protected function checkPermissions(): bool {
		return $this->mayReadTopologyPage();
	}

	protected function doAction(): void {
		$hosts = API::Host()->get(['output' => [], 'hostids' => [$this->getInput('id')], 'selectInventory' => self::FIELDS]);
		// no inventory (the mode "Disabled") is an empty list
		$inventory = $hosts ? array_filter(array_intersect_key((array) $hosts[0]['inventory'], array_flip(self::FIELDS)), static fn ($value): bool => $value !== '') : [];

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['inventory' => (object) $inventory],
			JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE
		)]));
	}
}
