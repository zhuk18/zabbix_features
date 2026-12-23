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
 * The texts of the results of the observations, one place for the list Topology observations (UI spec §12.11) and the window Last run (§12.7). All of them are plain text: the values that a
 * neighbor announced are data, and the caller puts them into tags that escape them.
 */
final class CTopologyObservationText {

	/**
	 * @return array  outcome name => label, in the order of CTopologyRunSummary::OUTCOMES
	 */
	public static function outcomes(): array {
		return [
			'applied' => _('Applied'), 'device_only' => _('Device only'), 'shadowed' => _('Shadowed'), 'conflict' => _('Conflict'), 'ambiguous' => _('Ambiguous'), 'old_snapshot' => _('Old data'),
			'port_limit' => _('Too many neighbors'), 'local_port_unresolved' => _('Local port unresolved'), 'duplicate_claim' => _('Duplicate claim')
		];
	}

	/**
	 * Why a result is what it is; '' when there is nothing to add.
	 *
	 * @param array  $observation  a row of CTopologyPrototype::getObservations()
	 * @param string $neighbor     the name of the neighbor as the caller shows it
	 */
	public static function reason(array $observation, string $neighbor): string {
		if (($observation['reason']['type'] ?? null) === 'blocking_link') {
			return _s('Blocked by the link %1$s', implode(' – ', $observation['reason']['ends']));
		}

		if (($observation['reason']['type'] ?? null) === 'other_neighbors') {
			return $observation['reason']['neighbors']
				? _s('Other neighbors on the port: %1$s', implode(', ', $observation['reason']['neighbors']))
				: _('Several claims on the port');
		}

		switch ($observation['outcome']) {
			case 'old_snapshot':
				return _('The snapshot is older than the freshness threshold: the row is used for no link and no Device');

			case 'local_port_unresolved':
				$reasons = ['name_on_several_ports' => _('The name of the local port is on several ports of the reporter'),
					'if_index_missing' => _('The local port number is no ifIndex of the reporter and no name matches'),
					'no_ports' => _('The reporter has no Ports snapshot'), 'name_not_found' => _('No port of the reporter has this name')
				];

				return ($reasons[$observation['reason']['reason'] ?? ''] ?? (string) ($observation['reason']['reason'] ?? '')).'. '.
					_('The row is used for no link and no Device.');

			case 'port_limit':
				return _('The reporter port has more neighbors than the limit: the row finds no Device, so none is made and no link');
		}

		if (($observation['far_port_reason'] ?? null) === 'port_not_advertised') {
			// 2.181 (D129, §4)
			return _s('%1$s does not advertise its port to %2$s. The link is drawn to the device.', $neighbor, $observation['reporter']['name']);
		}

		return $observation['outcome'] === 'device_only' ? _('No far port in the claim: no link') : '';
	}
}
