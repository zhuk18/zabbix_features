<?php

declare(strict_types=1);

/**
 * IngestWorker — `ingest.php --worker` (task 159 part 4; model 2.146 §6.1 "Requests and the executor"; D44; FR-0 decision 7, open question 13): the executor of the topology runs on the
 * frontend side. A long-lived process: every poll interval (TOPOLOGY_WORKER_POLL, 10 s) it writes `executor_seen_at` in the run row and, when a request waits and the run lock is free, starts ONE
 * full run as a child process (`ingest.php --if-requested` with the same PHP binary: in the CLI `PHP_BINARY` is the CLI), so every run starts with fresh memory, and waits for it. A `data`
 * request starts a run only TOPOLOGY_WORKER_MIN_INTERVAL (5 min) or more after the last run ended; `timer` and `user` at once (topology_worker_decision(), tested without a database). On SIGTERM
 * (or SIGINT) the worker stops between runs: a run that works is waited for, then the worker ends; a run that is killed is freed by the lock timeout and done again by the next run. Several workers
 * are allowed: the run lock keeps one run at a time, and any of them keeps `executor_seen_at` fresh.
 */
class IngestWorker {
	private bool $stop = false;
	private $db;
	private int $poll;
	private int $min_interval;
	/** @var string[] the options of the worker that the child run needs: the settings of the connection and the memory limit */
	private array $passthrough;
	private string $script;

	public function __construct($db, string $script, array $passthrough, int $poll = TOPOLOGY_WORKER_POLL, int $min_interval = TOPOLOGY_WORKER_MIN_INTERVAL) {
		$this->db = $db;
		$this->script = $script;
		$this->passthrough = $passthrough;
		$this->poll = max(1, $poll);
		$this->min_interval = max(0, $min_interval);
	}

	/** The command of the child run: the same PHP binary, `--if-requested`, and the options of the connection and of the memory that the worker has. */
	public function childCommand(): array {
		return array_merge([PHP_BINARY, $this->script, '--if-requested'], $this->passthrough);
	}

	public function stop(): void {
		$this->stop = true;
	}

	/** One poll: writes `executor_seen_at`, decides, and starts a run when it should (waits for it). Returns the decision. */
	public function poll(?int $now = null): string {
		$now ??= time();
		TopologyRunRow::seen($this->db, $now);
		$decision = topology_worker_decision(TopologyRunRow::fetch($this->db), $now, $this->min_interval);
		if ($decision === 'start') {
			$this->startRun();
		}

		return $decision;
	}

	private function startRun(): void {
		$row = TopologyRunRow::fetch($this->db);
		fwrite(STDOUT, date('Y-m-d H:i:s').' worker: a '.($row['requested_reason'] ?: 'request').' request waits: starting a run'."\n");
		$process = proc_open($this->childCommand(), [0 => ['file', '/dev/null', 'r'], 1 => STDOUT, 2 => STDERR], $pipes);
		if (!is_resource($process)) {
			fwrite(STDERR, date('Y-m-d H:i:s')." worker: the run could not be started\n");

			return;
		}
		// the executor is alive while it waits for a run: the poll writes executor_seen_at between the checks of the child (the run holds the lock; its own heartbeat is the run's)
		$last_seen = time();
		while (($status = proc_get_status($process))['running']) {
			usleep(200000);
			if (time() - $last_seen >= $this->poll) {
				TopologyRunRow::seen($this->db, time());
				$last_seen = time();
			}
		}
		proc_close($process);
		fwrite(STDOUT, date('Y-m-d H:i:s').' worker: the run ended (exit '.$status['exitcode'].")\n");
	}

	public function run(): int {
		if (function_exists('pcntl_async_signals')) {
			pcntl_async_signals(true);
			pcntl_signal(SIGTERM, fn () => $this->stop());
			pcntl_signal(SIGINT, fn () => $this->stop());
		}
		fwrite(STDOUT, date('Y-m-d H:i:s')." worker: started (poll {$this->poll} s, minimum interval {$this->min_interval} s)\n");
		while (!$this->stop) {
			try {
				$this->poll();
			}
			catch (Throwable $exception) {
				fwrite(STDERR, date('Y-m-d H:i:s').' worker: '.$exception->getMessage()."\n");      // the database was away or the row is not there: the next poll tries again
			}
			for ($waited = 0; $waited < $this->poll * 5 && !$this->stop; $waited++) {
				usleep(200000);
			}
		}
		fwrite(STDOUT, date('Y-m-d H:i:s')." worker: stopped\n");

		return 0;
	}
}
