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
 * The freshness threshold of a discovered link (topology-1-model.md "Freshness threshold") and the allowed age of a snapshot: the rules that turn the text of the setting "Link is stale after"
 * (Administration -> General -> Topology, UI spec 12.14) into numbers. No database access: each caller reads the raw text its own way. The API refuses a value outside the range on save.
 */
final class CTopologyFreshness {

	public const FRESH_DEFAULT = 604800;     // 7 days
	public const FRESH_MIN = 60;

	/**
	 * @param string|null $raw  the setting as stored (a time period, "7d"), or null when the row is not there
	 *
	 * @return int  seconds; the default for no row and for a text that is not a time period of at least a minute
	 */
	public static function freshSeconds(?string $raw): int {
		$seconds = self::intervalSeconds($raw);

		return $seconds !== null && $seconds >= self::FRESH_MIN ? $seconds : self::FRESH_DEFAULT;
	}

	/**
	 * The allowed age of a snapshot (topology-1-model.md §6.2, §8.8, 2.96; FR-B D-55): a snapshot whose clock is older than this is old. The number of intervals and the minimum are
	 * constants of this file (FR-B D-55 "define in the Spec").
	 */
	public const AGE_INTERVALS = 3;
	public const AGE_MIN = 600;      // seconds

	/**
	 * The simple update interval of an item (the part of the delay before the first `;`: flexible and scheduling intervals are not used) in seconds. Null when there is no base: the text is empty,
	 * 0 (a trapper rule, or an interval that is 0 with only flexible or scheduling intervals) or not an interval (an unresolved macro, text).
	 */
	public static function intervalSeconds(?string $text): ?int {
		if ($text === null) {
			return null;
		}

		$simple = explode(';', trim($text), 2)[0];

		if (preg_match('/^([0-9]{1,9})([smhdw]?)$/D', $simple, $m) !== 1) {
			return null;
		}

		$seconds = (int) $m[1] * ['' => 1, 's' => 1, 'm' => 60, 'h' => 3600, 'd' => 86400, 'w' => 604800][$m[2]];

		return $seconds > 0 ? $seconds : null;
	}

	/**
	 * @param int|null $base       the update interval of the rule (a dependent rule: of its first master that is not dependent), or the heartbeat when that item has "Discard unchanged with
	 *                             heartbeat"; null: no base
	 * @param int      $threshold  the freshness threshold (§8.8), the upper limit of every allowed age
	 *
	 * @return int  seconds: max(3 * base, 600), never more than the threshold; no base: the threshold
	 */
	public static function allowedAge(?int $base, int $threshold): int {
		if ($base === null) {
			return $threshold;
		}

		return min($threshold, max(self::AGE_INTERVALS * $base, self::AGE_MIN));
	}

	/**
	 * The base of the allowed age of the snapshot of a rule (model §6.2 2.96): the update interval of the rule, for a dependent rule the one of its first master that is not dependent; when the rule
	 * or that master has "Discard unchanged with heartbeat", the heartbeat instead. User macros are resolved on the host (its own, its templates, global); flexible and scheduling intervals are not
	 * used. No base (a trapper rule or master, an interval that does not resolve or is 0): null, the freshness threshold is the age. ONE definition for ingest and for the page (task 125 part 4:
	 * `GET /topo/snapshots` computes the state of a snapshot the way a run does).
	 *
	 * @param callable $select  function (string $sql): array of rows (assoc), for a SELECT with no parameters (the ids in it are integers); it may throw: the base is then null
	 */
	public static function ruleBase(callable $select, int $itemid): ?int {
		$one = static fn (string $sql): ?array => $select($sql)[0] ?? null;
		$resolve = static function (string $text, int $hostid) use ($select): string {
			if (!str_contains($text, '{$')) {
				return $text;
			}
			// the macros of the host, nearest first: its own, then its templates (breadth first), then the global ones
			$macros = [];
			$take = static function (array $rows) use (&$macros): void {
				foreach ($rows as $row) {
					$macros[$row['macro']] ??= $row['value'];
				}
			};
			$level = [$hostid];
			$seen = [$hostid => true];
			for ($depth = 0; $level && $depth < 20; $depth++) {
				$next = [];
				foreach ($level as $id) {
					$take($select('SELECT macro, value FROM hostmacro WHERE hostid = '.$id.' AND type = 0'));
					foreach ($select('SELECT templateid FROM hosts_templates WHERE hostid = '.$id) as $link) {
						if (!isset($seen[(int) $link['templateid']])) {
							$seen[(int) $link['templateid']] = true;
							$next[] = (int) $link['templateid'];
						}
					}
				}
				$level = $next;
			}
			$take($select('SELECT macro, value FROM globalmacro WHERE type = 0'));

			return (string) preg_replace_callback('/\{\$[A-Z0-9_.]+\}/', static fn (array $m): string => $macros[$m[0]] ?? $m[0], $text);
		};
		try {
			if (($rule = $one('SELECT itemid, hostid, type, delay, master_itemid FROM items WHERE itemid = '.$itemid)) === null) {
				return null;
			}
			$hostid = (int) $rule['hostid'];
			$master = $rule;
			for ($depth = 0; (int) $master['type'] === 18 && $master['master_itemid'] !== null && $depth < 20; $depth++) {
				if (($master = $one('SELECT itemid, hostid, type, delay, master_itemid FROM items WHERE itemid = '.(int) $master['master_itemid'])) === null) {
					return null;
				}
			}
			if ((int) $master['type'] === 18) {
				return null;      // a chain that never ends in an item with its own interval
			}
			// the heartbeat: "Discard unchanged with heartbeat" on the rule, else on that master (the clock is accurate only to it, §5.5 rule 7)
			foreach ([(int) $rule['itemid'], (int) $master['itemid']] as $id) {
				if (($beat = $one('SELECT params FROM item_preproc WHERE itemid = '.$id.' AND type = 20 ORDER BY step LIMIT 1')) !== null) {
					return self::intervalSeconds($resolve((string) $beat['params'], $hostid));
				}
			}
			if ((int) $master['type'] === 2) {
				return null;      // a Zabbix trapper: no interval
			}

			return self::intervalSeconds($resolve((string) $master['delay'], $hostid));
		}
		catch (Throwable $exception) {
			return null;      // a database that is only a stand-in of the Zabbix tables (a test) has no base for any rule
		}
	}
}
