<?php

/**
 * The cause of the last replacement of a link (topology-1-model.md §4.2, §8.4 "Superseded state", §8.6, §9.1; 2.159, D59 item 2): the attrs that a supersede writes next
 * to `superseded_at`, and that a revival clears with it. Shared by ingest (the run: §8.4, §8.5, §8.6) and the page (a manual link that takes the port: §9.1), so both write
 * and clear the same keys. No rule reads them: the stored topology decides the same with or without them. No framework calls here: the run loads
 * it through the autoloader of the frontend, as CTopologyRunSummary.
 */
class CTopologyReplacement {

	/** The keys of the cause, in the order they are written. */
	public const FIELDS = ['superseded_by', 'superseded_run', 'superseded_reporter', 'superseded_user'];

	/**
	 * The attrs of a link superseded at $at, with the cause. A part that is null is not written (an earlier value of it is removed: only the last replacement is kept).
	 *
	 * @param array       $attrs     the attrs of the link
	 * @param int         $at        superseded_at
	 * @param int|null    $by        the id of the link that took the port; null when the port stays without a link (FR-A R-15 rows 9, 15)
	 * @param string|null $run       the run_id of the run; null for an operator action (§9.1)
	 * @param int|null    $reporter  the host id of the reporter whose data replaced the link; null for an operator action and for §8.6
	 * @param string|null $user      the user id whose manual link took the port (§9.1); null otherwise
	 */
	public static function supersede(array $attrs, int $at, ?int $by, ?string $run, ?int $reporter = null, ?string $user = null): array {
		$attrs = self::clear($attrs);
		$attrs['superseded_at'] = $at;
		foreach (array_combine(self::FIELDS, [$by, $run, $reporter, $user]) as $key => $value) {
			if ($value !== null && $value !== '') {
				$attrs[$key] = $value;
			}
		}

		return $attrs;
	}

	/** The attrs of a link that is active again (revival, §8.4; a manual link declared again on a superseded pair): no superseded_at and no cause. */
	public static function clear(array $attrs): array {
		unset($attrs['superseded_at']);
		foreach (self::FIELDS as $key) {
			unset($attrs[$key]);
		}

		return $attrs;
	}

	/** The superseded_at and the cause of $attrs, to carry them over when a link changes form (a refinement, a pseudo port made a device_link). */
	public static function carry(array $from, array $to): array {
		foreach (array_merge(['superseded_at'], self::FIELDS) as $key) {
			if (array_key_exists($key, $from)) {
				$to[$key] = $from[$key];
			}
		}

		return $to;
	}
}
