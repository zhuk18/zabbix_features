#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_worker_decision.php — task 159 part 4 (model 2.146 §6.1 "Requests and the executor"; D44): the decision of the worker at one poll, for each reason and time, without a database:
 * no request: idle; the lock held: locked; a `data` request starts only 5 minutes or more after the last run ended; `timer` and `user` at once; a lock whose heartbeat is older than the timeout is free.
 * Usage: test_worker_decision.php
 */

require_once __DIR__.'/../topology_run.inc.php';

$failures = 0;
function check(bool $condition, string $description, $detail = null): void {
	global $failures;
	$failures += $condition ? 0 : 1;
	echo ($condition ? '  ok: ' : '  FAIL: ').$description.(!$condition && $detail !== null ? ' '.json_encode($detail) : '')."\n";
}

$NOW = 100000;
$row = static fn (array $over = []): array => $over + ['requested_at' => $NOW - 20, 'requested_reason' => 'user', 'owner' => '', 'heartbeat' => 0, 'finished_at' => $NOW - 3600];
$d = static fn (array $over = [], int $min = TOPOLOGY_WORKER_MIN_INTERVAL): string => topology_worker_decision($row($over), $NOW, $min);

check(TOPOLOGY_WORKER_POLL === 10 && TOPOLOGY_WORKER_MIN_INTERVAL === 300 && TOPOLOGY_EXECUTOR_MISSING_AFTER === 120, 'the defaults of D44 and D45: poll 10 s, minimum interval 5 min, executor missing after 2 minutes');
check(topology_worker_decision(null, $NOW) === 'idle', 'no row: idle');
check($d(['requested_at' => 0, 'requested_reason' => '']) === 'idle', 'no request waits: idle');

echo "\n=== the reasons that start at once ===\n";
foreach (['user', 'timer'] as $reason) {
	check($d(['requested_reason' => $reason]) === 'start', "a {$reason} request and a free lock: start");
	check($d(['requested_reason' => $reason, 'finished_at' => $NOW - 5]) === 'start', "a {$reason} request starts also 5 s after the last run ended (the minimum interval is for `data` only)");
	check($d(['requested_reason' => $reason, 'finished_at' => 0]) === 'start', "a {$reason} request and no run yet: start");
}

echo "\n=== a `data` request waits for the minimum interval ===\n";
check($d(['requested_reason' => 'data', 'finished_at' => $NOW - 5]) === 'wait', 'a `data` request, the last run ended 5 s ago: wait');
check($d(['requested_reason' => 'data', 'finished_at' => $NOW - 299]) === 'wait', 'the last run ended 299 s ago: wait');
check($d(['requested_reason' => 'data', 'finished_at' => $NOW - 300]) === 'start', 'the last run ended 300 s ago: start (5 minutes or more)');
check($d(['requested_reason' => 'data', 'finished_at' => $NOW - 7200]) === 'start', 'the last run ended long ago: start');
check($d(['requested_reason' => 'data', 'finished_at' => 0]) === 'start', 'a `data` request and no run has ended yet: start');
check($d(['requested_reason' => 'data', 'finished_at' => $NOW - 20], 5) === 'start', 'with a minimum interval of 5 s (the lab): a run ended 20 s ago: start');
check($d(['requested_reason' => 'data', 'finished_at' => $NOW - 2], 5) === 'wait', 'and 2 s ago: wait');
check($d(['requested_reason' => '']) === 'start', 'a request with no reason (a row from before 2.146) is a request: start');

echo "\n=== the lock ===\n";
foreach (['user', 'timer', 'data'] as $reason) {
	check($d(['requested_reason' => $reason, 'owner' => 'run:1', 'heartbeat' => $NOW - 5]) === 'locked', "a {$reason} request while a run holds the lock (heartbeat 5 s ago): locked, the worker waits");
	check($d(['requested_reason' => $reason, 'owner' => 'run:1', 'heartbeat' => $NOW - TOPOLOGY_RUN_LOCK_TIMEOUT - 1, 'finished_at' => 0]) === 'start', "a {$reason} request, the owner's heartbeat is older than the timeout: the lock is free: start");
}
check($d(['requested_reason' => 'user', 'owner' => 'action:1:x', 'heartbeat' => $NOW - 1]) === 'locked', 'an operator action holds the lock: locked');
check($d(['requested_at' => 0, 'owner' => 'run:1', 'heartbeat' => $NOW - 1]) === 'idle', 'no request and a run works: idle');

echo $failures ? "\nFAILED: {$failures}\n" : "\nOK: all checks passed\n";
exit($failures ? 1 : 0);
