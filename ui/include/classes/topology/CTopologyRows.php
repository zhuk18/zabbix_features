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
 * Task 213 (variant H): the rows of a topology rule are stored as observation rows (topo_lld_row, written by LLD); this reads the current ones back in the order that LLD
 * sorts them in (if_index, then the text of the row, byte order), as the JSON array of rows that the snapshot used to hold.
 */
class CTopologyRows {

	/**
	 * @param array $itemids  Discovery rule ids.
	 * @param bool  $enabled_only  true: the rows that the run reads (current and not disabled); false: the current rows.
	 *
	 * @return array  itemid => list of rows (arrays as decoded from the row text).
	 */
	public static function ofItems(array $itemids, bool $enabled_only = false): array {
		$rows = [];

		foreach (array_chunk(array_map('strval', $itemids), 1000) as $chunk) {
			$result = DBselect(
				'SELECT r.itemid,r.if_index,r.row_json FROM topo_lld_row r WHERE '.dbConditionId('r.itemid', $chunk).
					' AND r.status=0'.($enabled_only ? ' AND r.disabled=0' : '')
			);

			while ($row = DBfetch($result, false)) {
				$rows[(string) $row['itemid']][] = [(int) $row['if_index'], (string) $row['row_json']];
			}
		}

		foreach ($rows as $itemid => $list) {
			usort($list, static fn(array $a, array $b): int => $a[0] <=> $b[0] ?: strcmp($a[1], $b[1]));
			$rows[$itemid] = array_values(array_filter(array_map(static fn(array $r): mixed => json_decode($r[1], true), $list), 'is_array'));
		}

		return $rows;
	}

	/**
	 * A rule whose topology prototype (a section, its source or mapping) changed or was deleted (model §5.5 rule 6): its header and its rows go. The rows have no foreign key to the header, so both are deleted here.
	 */
	public static function drop(array $itemids): void {
		if ($itemids) {
			// the headers first, in the order of itemid, as LLD and topologyobservationrow.update lock them (model §5.4 "Writers", D111 item 2, D118 item 8): a writer of a value of the rule and this
			// change wait for each other and never deadlock
			DBselect('SELECT s.itemid FROM topo_lld_snapshot s WHERE '.dbConditionId('s.itemid', $itemids).' ORDER BY s.itemid FOR UPDATE');
			DB::delete('topo_lld_row', ['itemid' => $itemids]);
			DB::delete('topo_lld_source', ['itemid' => $itemids]);
			DB::delete('topo_lld_snapshot', ['itemid' => $itemids]);
			// model 2.146 §6.1 (D44): a snapshot deleted by a change of the sections (§5.5 rule 6) asks for a run, with the reason `data`, as the server does when it writes one
			CTopologyRunRow::requestData();
		}
	}
}
