<?php declare(strict_types = 0);
/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**
** This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
** without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
** See the GNU Affero General Public License for more details.
**
** You should have received a copy of the GNU Affero General Public License along with this program.
** If not, see <https://www.gnu.org/licenses/>.
**/


/**
 * The topology observations of a host (task 213): the objects that the topology rules of the host create, as the discovered items of a host. Visible to a user who can read the host.
 */
class CControllerTopologyObservationList extends CController {

	private array $host = [];

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'hostid' =>			'required|db hosts.hostid',
			'filter_name' =>	'string',
			'filter_kind' =>	'in -1,'.implode(',', [ZBX_TOPOLOGY_TYPE_PORTS, ZBX_TOPOLOGY_TYPE_NEIGHBORS, ZBX_TOPOLOGY_TYPE_DEVICE]),
			'filter_status' =>	'in -1,0,1',
			'filter_disabled' =>	'in -1,0,1'
		]);

		if (!$ret) {
			$this->setResponse(new CControllerResponseFatal());
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		$hosts = API::Host()->get([
			'output' => ['hostid', 'name', 'status', 'flags'],
			'hostids' => $this->getInput('hostid')
		]);

		if (!$hosts) {
			return false;
		}

		$this->host = $hosts[0];

		return true;
	}

	protected function doAction(): void {
		$filter = [
			'name' => trim($this->getInput('filter_name', '')),
			'kind' => (int) $this->getInput('filter_kind', -1),
			'status' => (int) $this->getInput('filter_status', -1),
			'disabled' => (int) $this->getInput('filter_disabled', -1)
		];

		$options = [
			'hostids' => [$this->host['hostid']],
			'selectResult' => API_OUTPUT_EXTEND,
			'sortfield' => 'name',
			'limit' => 5000
		];

		if ($filter['name'] !== '') {
			$options['search'] = $filter['name'];
		}

		if ($filter['kind'] >= 0) {
			$options['kinds'] = [$filter['kind']];
		}

		if ($filter['status'] >= 0) {
			$options['status'] = $filter['status'];
		}

		if ($filter['disabled'] >= 0) {
			$options['disabled'] = $filter['disabled'];
		}

		$rows = API::TopologyObservationRow()->get($options);

		$rules = $rows ? API::DiscoveryRule()->get([
			'output' => ['itemid', 'name'],
			'itemids' => array_unique(array_column($rows, 'itemid')),
			'preservekeys' => true
		]) : [];

		$response = new CControllerResponseData([
			'host' => $this->host,
			'filter' => $filter,
			'observations' => $rows,
			'rules' => $rules,
			'can_update' => CWebUser::getType() >= USER_TYPE_ZABBIX_ADMIN && API::Host()->get([
				'output' => [], 'hostids' => [$this->host['hostid']], 'editable' => true
			]) !== [],
			'csrf_token' => CCsrfTokenHelper::get('topologyobservation'),
			'user' => ['debug_mode' => $this->getDebugMode()]
		]);
		$response->setTitle(_('Topology observations'));
		$this->setResponse($response);
	}
}
