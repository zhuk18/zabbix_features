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
		'acceptchassis' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'allowhost' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'denyhost' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY],
		'convertjunction' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN, 'action' => CRoleHelper::ACTIONS_MANAGE_TOPOLOGY]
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
		return self::withRunLock(static fn () => CTopologyDeviceWrites::create($params, self::$userData));
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function update(array $params) {
		return self::withRunLock(static fn () => CTopologyDeviceWrites::update($params, self::$userData));
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function delete(array $params) {
		return self::withRunLock(static fn () => CTopologyDeviceWrites::delete($params, self::$userData));
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function merge(array $params) {
		return self::withRunLock(static fn () => CTopologyDeviceWrites::merge($params, self::$userData));
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function dismissduplicate(array $params) {
		return self::withRunLock(static fn () => CTopologyDeviceWrites::dismissDuplicate($params, self::$userData));
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function revokedismissal(array $params) {
		return self::withRunLock(static fn () => CTopologyDeviceWrites::revokeDismissal($params, self::$userData));
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function acceptchassis(array $params) {
		return self::withRunLock(static fn () => CTopologyDeviceWrites::acceptChassis($params, self::$userData));
	}

	/**
	 * @param array $params
	 *
	 * @throws APIException
	 *
	 * @return array|string
	 */
	public function allowhost(array $params) {
		return self::withRunLock(static fn () => CTopologyDeviceWrites::allowHost($params, self::$userData));
	}

	public function denyhost(array $params) {
		return self::withRunLock(static fn () => CTopologyDeviceWrites::denyHost($params, self::$userData));
	}

	/**
	 * "Convert to device" on a Junction (FR-C O-20, D161): one manual Device with a Port and a manual link for each anchor Port and "Keep manual" for every Device of the segment, in one
	 * transaction and one call.
	 *
	 * @param array $params  {sysname, device_class?, parts: [{portid, deviceids: []}, ...]}
	 *
	 * @throws APIException
	 *
	 * @return array  {deviceids, portids, linkids}
	 */
	public function convertjunction(array $params) {
		return self::withRunLock(static fn () => CTopologyJunctionWrites::convert($params, self::$userData));
	}
}
