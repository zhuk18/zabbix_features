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
 * The pages of topology prototypes (LLD spec §2.6): the parent of a prototype, on the page.
 */
class CTopologyPrototypeHelper {

	/**
	 * The discovery rule or discovery rule prototype (nested LLD, D118 item 10) that the user may edit.
	 *
	 * @return array|null  itemid, name, hostid, flags
	 */
	public static function getParent(string $itemid): ?array {
		$options = [
			'output' => ['itemid', 'name', 'hostid', 'flags'],
			'itemids' => $itemid,
			'editable' => true
		];
		$parents = API::DiscoveryRule()->get($options) ?: API::DiscoveryRulePrototype()->get($options);

		return $parents ? $parents[0] : null;
	}

	/**
	 * Is the parent made by LLD? Its prototype follows the one of its rule prototype and is not changed by a user.
	 */
	public static function isDiscovered(array $parent): bool {
		return ($parent['flags'] & ZBX_FLAG_DISCOVERY_CREATED) != 0;
	}
}
