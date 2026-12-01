-- topology-1-model.md §6.1 "Requests and the executor" (2.146; D41 item 8, D44; task 159 part 1): the reason of a request, the reason of the run that took it, and the time that the executor
-- (the worker or the CLI job with --if-requested) was last seen. Idempotent: running it again changes nothing.
-- requested_reason: '' (no request), 'data', 'timer' or 'user' (a waiting request is not replaced by a weaker reason: user > timer > data).
-- started_reason: the reason of the request that the last run took when it started ('' when it took none).
-- executor_seen_at: the executor writes it at each poll; `executor_missing` (FR-C V-21) is a request that waits while it is older than 3 poll intervals.
ALTER TABLE topo_run ADD COLUMN IF NOT EXISTS requested_reason VARCHAR(16) NOT NULL DEFAULT '' AFTER requested_by;
ALTER TABLE topo_run ADD COLUMN IF NOT EXISTS started_reason VARCHAR(16) NOT NULL DEFAULT '' AFTER started_by;
ALTER TABLE topo_run ADD COLUMN IF NOT EXISTS executor_seen_at INT UNSIGNED NOT NULL DEFAULT 0 AFTER heartbeat;
