/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

// Package runrow is the run row of the topology reconciliation (model §6.1, "Requests and the executor"): the port of
// database/topology/topology_run.inc.php (TopologyRunRow, topology_worker_decision, topology_run_state). The values and
// the statements are the same as the PHP ones, so a PHP worker and this process share the row and its lock.
package runrow

import (
	"fmt"
	"strconv"

	"golang.zabbix.com/agent2/pkg/zbxtopodb"
)

// The constants of topology_run.inc.php.
const (
	LockTimeout          = 120 // TOPOLOGY_RUN_LOCK_TIMEOUT
	HeartbeatEvery       = 10  // TOPOLOGY_RUN_HEARTBEAT_EVERY
	WorkerPoll           = 10  // TOPOLOGY_WORKER_POLL
	WorkerMinInterval    = 300 // TOPOLOGY_WORKER_MIN_INTERVAL
	ExecutorMissingAfter = 120 // TOPOLOGY_EXECUTOR_MISSING_AFTER
)

// Row is the row of topo_run (the columns that the executor reads).
type Row struct {
	RequestedAt     int64
	RequestedReason string
	RequestedBy     string
	Owner           string
	Heartbeat       int64
	FinishedAt      int64
	StartedReason   string
	ExecutorSeenAt  int64
	Status          string
	NormVersion     int64
}

// Ensure makes the row when there is none (INSERT IGNORE, as TopologyRunRow::ensure).
func Ensure(db *zbxtopodb.Conn) error {
	q := "INSERT IGNORE INTO topo_run (id) VALUES (1)"
	if zbxtopodb.IsPostgreSQL() {
		q = "INSERT INTO topo_run (id) VALUES (1) ON CONFLICT DO NOTHING"
	}
	_, err := db.Exec(q)
	return err
}

// Fetch gives the row, nil when there is none.
func Fetch(db *zbxtopodb.Conn) (*Row, error) {
	f, err := db.QueryRow("SELECT requested_at,requested_reason,requested_by,owner,heartbeat,finished_at,started_reason,executor_seen_at,status,norm_version FROM topo_run WHERE id=1", 10)
	if err != nil || f == nil {
		return nil, err
	}
	return &Row{RequestedAt: f[0].Int(), RequestedReason: f[1].S, RequestedBy: f[2].S, Owner: f[3].S, Heartbeat: f[4].Int(), FinishedAt: f[5].Int(),
		StartedReason: f[6].S, ExecutorSeenAt: f[7].Int(), Status: f[8].S, NormVersion: f[9].Int()}, nil
}

// Decision is topology_worker_decision: idle, locked, wait or start.
func Decision(r *Row, now int64, minInterval int64) string {
	if r == nil || r.RequestedAt <= 0 {
		return "idle"
	}
	if r.Owner != "" && r.Heartbeat >= now-LockTimeout {
		return "locked"
	}
	if r.RequestedReason == "data" && r.FinishedAt > 0 && now-r.FinishedAt < minInterval {
		return "wait"
	}
	return "start"
}

// Seen writes executor_seen_at.
func Seen(db *zbxtopodb.Conn, now int64) error {
	if err := Ensure(db); err != nil {
		return err
	}
	_, err := db.Exec("UPDATE topo_run SET executor_seen_at=" + strconv.FormatInt(now, 10) + " WHERE id=1")
	return err
}

// Owner gives the owner of the lock.
func Owner(db *zbxtopodb.Conn) (string, error) {
	f, err := db.QueryRow("SELECT owner FROM topo_run WHERE id=1", 1)
	if err != nil || f == nil {
		return "", err
	}
	return f[0].S, nil
}

// Lock takes the lock with one conditional UPDATE (TopologyRunRow::lock). A run ([startedBy, runID]) also becomes the
// running run and, with clearRequest, takes the waiting request and copies its reason to started_reason.
func Lock(db *zbxtopodb.Conn, owner string, now int64, startedBy, runID string, asRun, clearRequest bool) (bool, error) {
	if err := Ensure(db); err != nil {
		return false, err
	}
	set := "owner=" + db.Quote(owner) + ",heartbeat=" + strconv.FormatInt(now, 10)
	if asRun {
		set += ",status='running',started_at=" + strconv.FormatInt(now, 10) + ",finished_at=0,started_by=" + db.Quote(startedBy) + ",run_id=" + db.Quote(runID) + ",error=NULL,summary=NULL"
		if clearRequest {
			set += ",started_reason=IF(requested_at>0,requested_reason,''),requested_at=0,requested_by='',requested_reason=''"
		} else {
			set += ",started_reason=''"
		}
	}
	if _, err := db.Exec(fmt.Sprintf("UPDATE topo_run SET %s WHERE id=1 AND (owner='' OR heartbeat<%d)", set, now-LockTimeout)); err != nil {
		return false, err
	}
	o, err := Owner(db)
	return o == owner, err
}

// Heartbeat updates the heartbeat; false when the lock is no longer ours.
func Heartbeat(db *zbxtopodb.Conn, owner string, now int64) (bool, error) {
	if _, err := db.Exec(fmt.Sprintf("UPDATE topo_run SET heartbeat=%d WHERE id=1 AND owner=%s", now, db.Quote(owner))); err != nil {
		return false, err
	}
	o, err := Owner(db)
	return o == owner, err
}

// Release frees the lock.
func Release(db *zbxtopodb.Conn, owner string) error {
	_, err := db.Exec("UPDATE topo_run SET owner='' WHERE id=1 AND owner=" + db.Quote(owner))
	return err
}

// Write writes the status of the run that holds the lock (status, finished_at, error, summary).
func Write(db *zbxtopodb.Conn, owner, status string, finishedAt int64, errText *string, summary *string) error {
	e, s := "NULL", "NULL"
	if errText != nil {
		e = db.Quote(*errText)
	}
	if summary != nil {
		s = db.Quote(*summary)
	}
	_, err := db.Exec(fmt.Sprintf("UPDATE topo_run SET status=%s,finished_at=%d,error=%s,summary=%s WHERE id=1 AND owner=%s", db.Quote(status), finishedAt, e, s, db.Quote(owner)))
	return err
}

// RequestedBy gives who requested the run that waits ("" when none).
func RequestedBy(db *zbxtopodb.Conn) (string, error) {
	f, err := db.QueryRow("SELECT requested_by FROM topo_run WHERE id=1 AND requested_at>0", 1)
	if err != nil || f == nil {
		return "", err
	}
	return f[0].S, nil
}
