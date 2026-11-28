<?php

/**
 * The partial run of an operator action (topology-1-model.md §6.1 "Partial run", 2.132; §9.6 Accept discovery, 2.131): the code of `database/topology/discovery/ingest.php --zabbix-host`, run in the
 * web request as a child process (one code path with the CLI: the stages, the rules and the rows are those of a run). It runs under the run lock that the action holds (`--lock-owner`): no other run
 * starts between the change of the action and the partial run, and the action frees the lock. The connection of the child is a new one with the settings of this request ($DB); the password goes in the
 * environment of the child, not in its command line. A partial run is not the last run of the page (§12.7): it writes no run row.
 */
class CTopologyPartialRun {

	/** The longest time the request waits for the child, in seconds; the lock heartbeat of the child keeps the lock meanwhile. */
	public const TIMEOUT = 100;

	/**
	 * @param string[] $hosts       technical names of the reporter hosts
	 * @param string   $lock_owner  the owner of the run lock that this request holds
	 *
	 * @return array  ['ok' => bool, 'code' => exit code, 'error' => text (when not ok), 'seconds' => float]
	 */
	public static function run(array $hosts, string $lock_owner): array {
		global $DB;

		$started = microtime(true);
		$hosts = array_values(array_unique(array_filter($hosts, static fn ($host): bool => $host !== '')));
		if (!$hosts) {
			return ['ok' => true, 'code' => 0, 'error' => '', 'seconds' => 0.0];
		}

		$postgres = ($DB['TYPE'] ?? '') === ZBX_DB_POSTGRESQL;
		$dsn = ($postgres ? 'pgsql:' : 'mysql:').'host='.$DB['SERVER'].((int) ($DB['PORT'] ?? 0) > 0 ? ';port='.(int) $DB['PORT'] : '').';dbname='.$DB['DATABASE'];
		$command = [self::php(), __DIR__.'/../../../../database/topology/discovery/ingest.php', '--pdo-dsn', $dsn, '--pdo-user', (string) $DB['USER'], '--lock-owner', $lock_owner];
		foreach ($hosts as $host) {
			array_push($command, '--zabbix-host', $host);
		}
		$environment = ['TOPOLOGY_PDO_PASSWORD' => (string) ($DB['PASSWORD'] ?? ''), 'TMPDIR' => sys_get_temp_dir(), 'PATH' => '/usr/local/bin:/usr/bin:/bin'];
		$process = @proc_open($command, [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes, null, $environment);
		if (!is_resource($process)) {
			return ['ok' => false, 'code' => -1, 'error' => 'The partial run could not be started.', 'seconds' => 0.0];
		}

		$output = '';
		$code = -1;
		foreach ([1, 2] as $i) {
			stream_set_blocking($pipes[$i], false);
		}
		while (true) {
			$status = proc_get_status($process);
			$read = [$pipes[1], $pipes[2]];
			$write = $except = null;
			if (@stream_select($read, $write, $except, 0, 200000) > 0) {
				foreach ($read as $pipe) {
					$output .= (string) fread($pipe, 65536);
				}
			}
			if (!$status['running']) {
				$code = (int) $status['exitcode'];      // the exit code is valid in the first status after the end
				$output .= (string) stream_get_contents($pipes[1]).(string) stream_get_contents($pipes[2]);
				break;
			}
			if (microtime(true) - $started > self::TIMEOUT) {
				proc_terminate($process, 9);
				proc_close($process);

				return ['ok' => false, 'code' => -2, 'error' => 'The partial run took longer than '.self::TIMEOUT.' s and was stopped.', 'seconds' => microtime(true) - $started];
			}
		}
		fclose($pipes[1]);
		fclose($pipes[2]);
		proc_close($process);

		// 0 done, 3 done with warnings (the list "Needs attention" is not empty): both are a finished run (§12.7)
		$ok = in_array($code, [0, 3], true);

		return ['ok' => $ok, 'code' => $code, 'error' => $ok ? '' : trim(mb_substr($output, -400)), 'seconds' => microtime(true) - $started];
	}

	/** The PHP CLI binary: PHP_BINARY of a web request is php-fpm or apache, not a CLI. */
	private static function php(): string {
		$candidate = PHP_BINDIR.'/php';

		return is_executable($candidate) ? $candidate : '/usr/bin/php';
	}
}
