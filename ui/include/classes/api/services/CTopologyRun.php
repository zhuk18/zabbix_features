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
 * Topology API: the ingest run (model §6.1, §6.11) (`topologyrun`; API spec 0.16 §3, §5.6, §6.4, §7). Stage 2 of plan D18: the frame; no method does its work yet.
 */
class CTopologyRun extends CTopologyApiService {

	public const ACCESS_RULES = [
		'get' =>	['min_user_type' => USER_TYPE_ZABBIX_USER],
		'request' =>	['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_RUN_TOPOLOGY_RECONCILIATION]
	];

	// no table here: the table of this service is not in include/schema.inc.php yet (stage 3 adds it with the reads); no method reads or writes `topo_*` in stage 2

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function get(array $params) {
		return CTopologyGets::run(self::$userData, $params);
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function request(array $params) {
		self::notImplemented();
	}
}
