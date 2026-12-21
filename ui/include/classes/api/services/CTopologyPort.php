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
 * Topology API: Port (model §3.3) (`topologyport`; API spec 0.16 §3, §5.2, §6.2, §7). Stage 2 of plan D18: the frame. Task 232: `update` (name, description, binding), task 234: `create` and `delete` (CTopologyPortWrites).
 */
class CTopologyPort extends CTopologyApiService {

	public const ACCESS_RULES = [
		'get' =>	['min_user_type' => USER_TYPE_ZABBIX_USER],
		'create' =>	['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'update' =>	['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'delete' =>	['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY]
	];

	protected $tableName = 'topo_nodes';
	protected $tableAlias = 't';

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function get(array $params) {
		return CTopologyGets::ports(self::$userData, $params);
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function create(array $params) {
		return self::withRunLock(static fn () => CTopologyPortWrites::create($params, self::$userData));
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function update(array $params) {
		return self::withRunLock(static fn () => CTopologyPortWrites::update($params, self::$userData));
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function delete(array $params) {
		return self::withRunLock(static fn () => CTopologyPortWrites::delete($params, self::$userData));
	}
}
