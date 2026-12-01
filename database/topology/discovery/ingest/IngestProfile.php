<?php
/*
** Task 146 (D24): the profile of a run, behind `ingest.php --profile <file>`. Timing only: no rule, no statement and no stored value changes; without the option nothing of this class runs (every
** hook is one `IngestProfile::$on` test) and the run summary is the same. With the option the run writes a JSON file:
**
**  - `steps`: for each stage (model §6.0) and step (`IngestProfile::step()`), the statements of the run: how many, the time in reads (SELECT, SHOW), in writes (INSERT, UPDATE, DELETE, REPLACE and
**    the commit), in coordination (the run row `topo_run`, the lock, the heartbeat, the run summary), the rows read (rows the database returned) and the rows written (rows affected), and the
**    wall time of the step; PHP processing = wall time - the three database times;
**  - `sites`: the same for each call site (file:line of the code that sent the statement) and each statement text (numbers and strings of the text replaced), the sample of the text, the number of
**    statements, the time and the rows: the list of what is read again and what is slow (task 146 part 5);
**  - `totals`: the four shares (database reads, database writes, PHP, coordination), the peak memory, the number of statements.
**
** The time of a statement is taken around the call of PDO (the answer is buffered, so the time of a SELECT includes the transfer of its rows). PHP is what is left. The cost of the profile itself
** (a backtrace for each statement, about 20 microseconds) is in PHP and is measured: `profile_overhead_seconds`.
*/
class IngestProfile {
	public static bool $on = false;
	public static string $file = '';
	public static string $stage = 'normalize';
	public static string $step = 'start';
	/** @var array<string, array> "stage|step" => counters */
	private static array $steps = [];
	/** @var array<string, array> */
	private static array $sites = [];
	private static float $step_at = 0.0;
	private static float $overhead = 0.0;
	private static float $started = 0.0;
	/** @var array<string, float> the peak memory (bytes) at the end of each stage */
	private static array $stage_peak = [];

	public static function start(string $file, float $started): void {
		self::$on = true;
		self::$file = $file;
		self::$started = $started;
		self::$step_at = microtime(true);
		self::counters();
	}

	/** The run enters a stage (called by ingest_stage()). */
	public static function stage(string $to): void {
		if (!self::$on) {
			return;
		}
		self::close();
		self::$stage_peak[self::$stage] = memory_get_peak_usage(true);
		self::$stage = $to;
		self::$step = $to;
		self::counters();
	}

	/** The run enters a step of the stage that it is in. */
	public static function step(string $step): void {
		if (!self::$on || self::$step === $step) {
			return;
		}
		self::close();
		self::$step = $step;
		self::counters();
	}

	private static function key(): string {
		return self::$stage.'|'.self::$step;
	}

	private static function counters(): void {
		$key = self::key();
		if (!isset(self::$steps[$key])) {
			self::$steps[$key] = ['stage' => self::$stage, 'step' => self::$step, 'wall' => 0.0, 'queries' => 0, 'reads' => 0, 'read_s' => 0.0, 'read_rows' => 0, 'writes' => 0, 'write_s' => 0.0,
				'write_rows' => 0, 'coord' => 0, 'coord_s' => 0.0, 'coord_rows' => 0];
		}
		self::$step_at = microtime(true);
	}

	private static function close(): void {
		self::$steps[self::key()]['wall'] += microtime(true) - self::$step_at;
	}

	/**
	 * One statement that has run. $kind: read | write | coord (by the statement text, see kind()); $seconds: the time around the PDO call; $rows: rows returned (read) or affected (write).
	 */
	public static function statement(string $sql, float $seconds, int $rows, ?string $kind = null): void {
		$t = microtime(true);
		$kind ??= self::kind($sql);
		$row = &self::$steps[self::key()];
		$row['queries']++;
		switch ($kind) {
			case 'read':
				$row['reads']++;
				$row['read_s'] += $seconds;
				$row['read_rows'] += $rows;
				break;
			case 'write':
				$row['writes']++;
				$row['write_s'] += $seconds;
				$row['write_rows'] += $rows;
				break;
			default:
				$row['coord']++;
				$row['coord_s'] += $seconds;
				$row['coord_rows'] += $rows;
		}
		unset($row);
		$site = '?';
		foreach (debug_backtrace(DEBUG_BACKTRACE_IGNORE_ARGS, 6) as $frame) {
			// the frame of the PDO wrapper call (exec, query, execute, commit, ...) has the file and line of the code that sent the statement
			if (isset($frame['class']) && in_array($frame['class'], ['IngestDb', 'IngestDbStatement'], true)) {
				$site = basename($frame['file'] ?? '?').':'.($frame['line'] ?? 0);
				break;
			}
		}
		$text = substr(preg_replace(['/\'(?:[^\'\\\\]|\\\\.)*\'/', '/\b\d+\b/', '/\s+/', '/(\?,\s*)+\?/', '/IN \((?:\?|\d)(?:,\s*[?\d]+)*\)/'], ['?', '?', ' ', '?', 'IN (…)'], $sql), 0, 300);
		$id = $site.' '.md5($text);
		if (!isset(self::$sites[$id])) {
			self::$sites[$id] = ['site' => $site, 'kind' => $kind, 'sql' => $text, 'stage' => self::$stage, 'step' => self::$step, 'n' => 0, 'seconds' => 0.0, 'rows' => 0, 'max_seconds' => 0.0];
		}
		self::$sites[$id]['n']++;
		self::$sites[$id]['seconds'] += $seconds;
		self::$sites[$id]['rows'] += $rows;
		self::$sites[$id]['max_seconds'] = max(self::$sites[$id]['max_seconds'], $seconds);
		self::$overhead += microtime(true) - $t;
	}

	/** read, write or coord by the first word and the tables of the statement. The run row and the locks are coordination (§6.1). */
	public static function kind(string $sql): string {
		$sql = ltrim($sql);
		if (stripos($sql, 'topo_run') !== false && stripos($sql, 'topo_run_input') === false || preg_match('/\b(GET_LOCK|RELEASE_LOCK|IS_FREE_LOCK)\b/i', $sql) || preg_match('/^(LOCK|UNLOCK)\b/i', $sql)) {
			return 'coord';
		}
		$word = strtoupper(strtok($sql, " \t\n("));

		return match ($word) {
			'SELECT', 'SHOW', 'WITH', 'DESCRIBE', 'EXPLAIN' => 'read',
			'INSERT', 'UPDATE', 'DELETE', 'REPLACE', 'TRUNCATE', 'ALTER', 'CREATE', 'DROP' => 'write',
			default => 'coord'
		};
	}

	/** Time that is not a statement but belongs to coordination (the heartbeat, the lock, the run summary: serialization). */
	public static function coordination(string $what, float $seconds): void {
		if (self::$on) {
			self::statement($what, $seconds, 0, 'coord');
		}
	}

	public static function finish(array $summary_stats): void {
		if (!self::$on) {
			return;
		}
		self::close();
		self::$stage_peak[self::$stage] = memory_get_peak_usage(true);
		$totals = ['reads_s' => 0.0, 'writes_s' => 0.0, 'coord_s' => 0.0, 'queries' => 0, 'read_rows' => 0, 'write_rows' => 0];
		$steps = [];
		foreach (self::$steps as $row) {
			if ($row['queries'] === 0 && $row['wall'] < 0.005) {
				continue;
			}
			$row['php_s'] = max(0.0, $row['wall'] - $row['read_s'] - $row['write_s'] - $row['coord_s']);
			$totals['reads_s'] += $row['read_s'];
			$totals['writes_s'] += $row['write_s'];
			$totals['coord_s'] += $row['coord_s'];
			$totals['queries'] += $row['queries'];
			$totals['read_rows'] += $row['read_rows'];
			$totals['write_rows'] += $row['write_rows'];
			$steps[] = array_map(static fn ($v) => is_float($v) ? round($v, 4) : $v, $row);
		}
		$wall = microtime(true) - self::$started;
		uasort(self::$sites, static fn (array $a, array $b): int => $b['seconds'] <=> $a['seconds']);
		$sites = array_map(static fn (array $s): array => array_map(static fn ($v) => is_float($v) ? round($v, 4) : $v, $s), array_values(self::$sites));
		$totals['wall_s'] = $wall;
		$totals['php_s'] = max(0.0, $wall - $totals['reads_s'] - $totals['writes_s'] - $totals['coord_s']);
		$out = ['steps' => $steps, 'sites' => $sites, 'totals' => array_map(static fn ($v) => is_float($v) ? round($v, 4) : $v, $totals),
			'stage_peak_memory_bytes' => self::$stage_peak, 'peak_memory_bytes' => memory_get_peak_usage(true), 'profile_overhead_seconds' => round(self::$overhead, 4), 'stats' => $summary_stats];
		@file_put_contents(self::$file, json_encode($out, JSON_PARTIAL_OUTPUT_ON_ERROR | JSON_INVALID_UTF8_SUBSTITUTE));
	}
}
