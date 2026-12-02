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
 * Topology API: Device (model §3.2) (`topologydevice`; API spec 0.16 §3, §5.1, §6.1, §7). Stage 2 of plan D18: the frame; no method does its work yet.
 */
class CTopologyDevice extends CTopologyApiService {

	public const ACCESS_RULES = [
		'get' =>	['min_user_type' => USER_TYPE_ZABBIX_USER],
		'create' =>	['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'update' =>	['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'delete' =>	['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'merge' =>	['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'dismissduplicate' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'revokedismissal' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'acceptchassis' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY]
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
		return CTopologyGets::devices(self::$userData, $params);
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function create(array $params) {
		self::notImplemented();
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function update(array $params) {
		// API spec 0.16 §7.2: a call that sets or removes a `proxyid` needs a Super admin (the rows of the table are by the fields the call changes; the rest of the rights are stage 4)
		foreach ($params as $device) {
			if (is_array($device) && array_key_exists('proxyid', $device) && self::$userData['type'] != USER_TYPE_SUPER_ADMIN) {
				self::exception(ZBX_API_ERROR_PERMISSIONS, _('No permissions to referred object or it does not exist!'));
			}
		}

		self::notImplemented();
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function delete(array $params) {
		self::notImplemented();
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function merge(array $params) {
		self::notImplemented();
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function dismissduplicate(array $params) {
		self::notImplemented();
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function revokedismissal(array $params) {
		self::notImplemented();
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function acceptchassis(array $params) {
		self::notImplemented();
	}
}
