<?php

/**
 * Junction projection (topology-1-model.md §12.6, task 104): a UI-only projection, computed on read, nothing is stored. Pure: no database, no framework calls, so that a unit test
 * can run it.
 *
 * Rule: for a reporter Port P, if the latest usable snapshot of ONE NEIGHBORS rule has two or more rows that resolve to different Devices, and P has no active manual link, the
 * projection is anchored at P and connects those Devices. Rows of different rules are not combined to trigger it; several rows of one Device do not trigger it. Access: the
 * condition is evaluated on the Devices the user can see; fewer than two visible Devices give no projection.
 *
 * One segment, one Junction (UI 0.14 §12.6, D143, server/051): the segment of a projection is its anchor Device and its Devices. Projections with equal segments (after the access rule above)
 * and anchors on different Devices are one entry with `parts`. A Device that anchors two projections of one segment (a loop, a redundant uplink) keeps them apart: its parts are not merged.
 */
class CTopologyJunction {

	/**
	 * @param array      $rows        the usable observation rows: each ['itemid' => the rule, 'port_id' => the reporter Port, 'device_id' => the Device the row resolves to, 'outcome' => the outcome of the observation; `old_snapshot` rows count (2.128) and make the projection stale]
	 * @param array      $suppressed  Port ids that have an active manual link (the key is the id; the value is ignored)
	 * @param array|null $visible     Device ids the user can see (the key is the id); null = every Device. The rows of a Port of a reporter that is not in it make nothing (access spec §3.4): no Junction
	 *                                there and no part of a merged one, and nothing says that there is one
	 * @param array      $reporters   Port id => the Device id that reports it (a Device is never a member of the projection on its own Port)
	 *
	 * @return array  list of ['port_id' => P, 'device_ids' => [the Devices, sorted by id], 'stale' => bool: every rule of it has an old snapshot], sorted by Port id
	 */
	public static function project(array $rows, array $suppressed, ?array $visible, array $reporters = []): array {
		// model §8.4: gone rows (outcome old_snapshot) make a junction only on a port without a current row, and only those with the newest last_seen of the port
		$current = [];
		$newest_gone = [];
		foreach ($rows as $row) {
			$port = (string) $row['port_id'];
			if (($row['outcome'] ?? '') !== 'old_snapshot') {
				$current[$port] = true;
			}
			else {
				$newest_gone[$port] = max($newest_gone[$port] ?? 0, (int) ($row['last_seen'] ?? 0));
			}
		}

		$by_rule = [];
		$old_rule = [];
		foreach ($rows as $row) {
			$port = (string) $row['port_id'];
			if (($row['device_id'] ?? null) === null || (($row['outcome'] ?? '') === 'old_snapshot'
					&& (isset($current[$port]) || (int) ($row['last_seen'] ?? 0) < $newest_gone[$port]))) {
				continue;
			}
			$device = (string) $row['device_id'];
			$reporter = $reporters[$port] ?? null;
			if (isset($suppressed[$port]) || ($visible !== null && (!isset($visible[$device]) || ($reporter !== null && !isset($visible[$reporter]))))
					|| $reporter === $device) {
				continue;
			}
			$by_rule[$port][(string) $row['itemid']][$device] = true;
			// 2.128 (§12.6 "Old snapshot"): the rows of an old snapshot count with the Device that their observation keeps; a rule is old when its rows are
			$old_rule[$port][(string) $row['itemid']] = ($old_rule[$port][(string) $row['itemid']] ?? true) && ($row['outcome'] ?? '') === 'old_snapshot';
		}

		$junctions = [];
		foreach ($by_rule as $port => $rules) {
			$members = [];
			$stale = true;       // stale when every rule that makes the projection has an old snapshot (2.128)
			foreach ($rules as $itemid => $devices) {
				if (count($devices) >= 2) {
					$members += $devices;
					$stale = $stale && $old_rule[$port][$itemid];
				}
			}
			if ($members) {
				$ids = array_map('strval', array_keys($members));
				sort($ids, SORT_NUMERIC);
				$junctions[] = ['port_id' => (string) $port, 'device_ids' => $ids, 'stale' => $stale];
			}
		}
		usort($junctions, static fn (array $a, array $b): int => (int) $a['port_id'] <=> (int) $b['port_id']);

		return self::mergeSegments($junctions, $reporters);
	}

	/**
	 * D143: projections of equal segments and different anchor Devices become one entry.
	 *
	 * @param array $junctions  the entries of project(), sorted by Port id
	 * @param array $reporters  Port id => the Device id that reports it
	 *
	 * @return array  the entries, sorted by the Port id of the entry (the lowest Port of a merged one). A merged entry has `parts`: list of ['port_id', 'reporter', 'stale', 'device_ids' (the Devices of
	 *                that part's own rows)], sorted by Port id; `device_ids` is the segment without the Device of the first part; `stale` is true when every part is stale
	 */
	public static function mergeSegments(array $junctions, array $reporters): array {
		$groups = [];
		foreach ($junctions as $index => $junction) {
			$reporter = $reporters[$junction['port_id']] ?? null;
			if ($reporter === null) {
				continue;
			}
			$segment = array_unique(array_merge([(string) $reporter], $junction['device_ids']));
			sort($segment, SORT_NUMERIC);
			$groups[implode(',', $segment)][] = $index;
		}

		$merged_into = [];
		$result = [];
		foreach ($groups as $indexes) {
			$anchors = [];
			foreach ($indexes as $index) {
				$anchors[$reporters[$junctions[$index]['port_id']]][] = $index;
			}
			$eligible = [];
			foreach ($anchors as $anchor_indexes) {
				if (count($anchor_indexes) === 1) {
					$eligible[] = $anchor_indexes[0];
				}
			}
			if (count($eligible) < 2) {
				continue;
			}
			sort($eligible);      // the entries are sorted by Port id
			$parts = [];
			$stale = true;
			foreach ($eligible as $index) {
				$junction = $junctions[$index];
				$parts[] = ['port_id' => $junction['port_id'], 'reporter' => (string) $reporters[$junction['port_id']], 'stale' => $junction['stale'], 'device_ids' => $junction['device_ids']];
				$stale = $stale && $junction['stale'];
				$merged_into[$index] = true;
			}
			$segment = [];
			foreach ($parts as $part) {
				$segment = array_merge($segment, [$part['reporter']], $part['device_ids']);
			}
			$segment = array_values(array_diff(array_unique($segment), [$parts[0]['reporter']]));
			sort($segment, SORT_NUMERIC);
			$result[] = ['port_id' => $parts[0]['port_id'], 'device_ids' => array_map('strval', $segment), 'stale' => $stale, 'parts' => $parts];
		}
		foreach ($junctions as $index => $junction) {
			if (!isset($merged_into[$index])) {
				$result[] = $junction;
			}
		}
		usort($result, static fn (array $a, array $b): int => (int) $a['port_id'] <=> (int) $b['port_id']);

		return $result;
	}
}
