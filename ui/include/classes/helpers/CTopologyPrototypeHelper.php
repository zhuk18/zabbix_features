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

	/**
	 * The name of the template before an inherited prototype, as in the lists of the other prototypes: the template where the
	 * prototype was made, with a link to the list of its rule there when the user may open it.
	 *
	 * @param string $templateid     the parent prototype, "0" for a prototype of its own
	 * @param bool   $provide_links  may the user open the pages of templates
	 */
	public static function makeTemplatePrefix(string $templateid, bool $provide_links): ?array {
		if (bccomp($templateid, '0') == 0) {
			return null;
		}

		$rule = null;

		while (bccomp($templateid, '0') != 0) {
			$parents = API::TopologyPrototype()->get([
				'output' => ['templateid'],
				'topology_prototypeids' => $templateid,
				'selectDiscoveryRule' => ['itemid', 'hostid'],
				'selectDiscoveryRulePrototype' => ['itemid', 'hostid']
			]);

			if (!$parents) {
				$rule = null;
				break;
			}

			$rule = $parents[0]['discoveryRule'] ?: $parents[0]['discoveryRulePrototype'];
			$templateid = (string) $parents[0]['templateid'];
		}

		$templates = $rule ? API::Template()->get([
			'output' => ['name'],
			'templateids' => $rule['hostid']
		]) : [];
		$name = new CSpan($templates ? $templates[0]['name'] : _('Inaccessible template'));

		if ($templates && $provide_links && API::Template()->get([
			'output' => [],
			'templateids' => $rule['hostid'],
			'editable' => true
		])) {
			$name = (new CLink($templates[0]['name'],
				(new CUrl('zabbix.php'))
					->setArgument('action', 'topologyprototype.list')
					->setArgument('parent_discoveryid', $rule['itemid'])
					->setArgument('context', 'template')
			))->addClass(ZBX_STYLE_LINK_ALT);
		}

		return [$name->addClass(ZBX_STYLE_GREY), NAME_DELIMITER];
	}
}
