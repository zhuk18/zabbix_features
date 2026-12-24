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
 * The pages of topology prototypes: the discovery rule or discovery rule prototype of a page.
 */
class CTopologyPrototypeHelper {

	/**
	 * The discovery rule or discovery rule prototype that the user may edit.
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
	 * Is the parent made by LLD? Its prototypes follow the ones of its rule prototype and are not changed by a user.
	 */
	public static function isDiscovered(array $parent): bool {
		return ($parent['flags'] & ZBX_FLAG_DISCOVERY_CREATED) != 0;
	}

	/**
	 * The number of topology prototypes of each rule.
	 */
	public static function getCounts(array $itemids): array {
		$counts = [];

		if ($itemids) {
			foreach (API::TopologyPrototype()->get(['output' => ['itemid'], 'discoveryids' => $itemids]) as $tp) {
				$counts[$tp['itemid']] = ($counts[$tp['itemid']] ?? 0) + 1;
			}
		}

		return $counts;
	}
}
