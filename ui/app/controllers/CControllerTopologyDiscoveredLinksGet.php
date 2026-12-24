<?php

/**
 * GET topology.discoveredlinks.get (topology-1-model.md "API") — NEIGHBORS evidence recorded by ingest.
 *
 * Optional: outcome (one or more of applied|device_only|shadowed|conflict|ambiguous; default: everything except
 * applied), device_id (only observations resolved to that remote Device), reporter_hostid (one reporter host), port_id (reported on that
 * Port, or the claim of a link that ends at it; 2.57), precision (port|device: how precisely the far
 * end was identified, topology-1-model.md "API"), limit.
 *
 * JSON only. Strings in the response originate from LLDP/CDP (topology-1-model.md "Security: untrusted strings") and are data: whoever renders them
 * must escape. The JSON hex flags below only guarantee the payload is inert if it is ever embedded in HTML; they
 * are not a substitute for escaping at render time.
 */
class CControllerTopologyDiscoveredLinksGet extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		$ret = $this->validateJsonInput([
			'outcome' => 'array',
			'device_id' => 'id',
			'reporter_hostid' => 'id',
			'port_id' => 'id',
			'contradicted' => 'in 0,1',
			'precision' => 'in port,device',
			'limit' => 'int32|ge 1|le 5000'
		]);

		if ($ret && $this->hasInput('outcome')) {
			foreach ((array) $this->getInput('outcome') as $outcome) {
				if (!is_string($outcome) || !in_array($outcome, CTopologyPrototype::OBSERVATION_OUTCOMES, true)) {
					error(_s('Incorrect value "%1$s" for "%2$s" field.', is_scalar($outcome) ? $outcome : '', 'outcome'));

					return false;
				}
			}
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY);
	}

	protected function doAction() {
		$outcomes = $this->hasInput('outcome') ? array_values((array) $this->getInput('outcome')) : null;
		$observations = CTopologyPrototype::getObservations($outcomes,
			$this->hasInput('device_id') ? $this->getInput('device_id') : null,
			(int) $this->getInput('limit', 500),
			(int) $this->getInput('contradicted', 0) === 1,
			$this->hasInput('precision') ? $this->getInput('precision') : null,
			$this->hasInput('reporter_hostid') ? $this->getInput('reporter_hostid') : null,
			$this->hasInput('port_id') ? $this->getInput('port_id') : null
		);

		$this->setResponse(new CControllerResponseData([
			'main_block' => json_encode(['observations' => $observations],
				JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE)
		]));
	}
}
