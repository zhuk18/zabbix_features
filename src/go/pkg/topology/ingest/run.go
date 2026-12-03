/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

// Package ingest is the full run of the topology reconciliation in Go (server/004 part 3): the port of
// database/topology/discovery/ingest.php and its modules. The PHP code is the reference; the rules are frozen (D25).
package ingest

import (
	"errors"
	"time"

	"golang.zabbix.com/agent2/pkg/zbxtopodb"
)

// ErrLockLost stops a run whose lock was taken by another run (its heartbeat timed out).
var ErrLockLost = errors.New("the run lock was taken by another run (the heartbeat timed out); this run stops")

// Context is what the executor gives a run: the clock of the run and the check of its lock.
type Context struct {
	Now       int64              // the time of the run (PHP: $now, one value for the run)
	LockLost  func() bool        // true when the heartbeat found the lock taken by another
	Stages    map[string]float64 // normalize, self, observe, reconcile, closing (§6.11 stats.stages)
	stage     string
	stageAt   time.Time
	StartedAt time.Time
}

// NewContext starts the clock of a run.
func NewContext(now int64, lockLost func() bool) *Context {
	t := time.Now()
	return &Context{Now: now, LockLost: lockLost, StartedAt: t, stage: "normalize", stageAt: t,
		Stages: map[string]float64{"normalize": 0, "self": 0, "observe": 0, "reconcile": 0, "closing": 0}}
}

// Stage moves the clock of the run to the next stage (PHP ingest_stage()).
func (c *Context) Stage(to string) {
	t := time.Now()
	c.Stages[c.stage] += t.Sub(c.stageAt).Seconds()
	c.stage, c.stageAt = to, t
}

// Tick is the place of a heartbeat check in a loop of the run (PHP ingest_tick()): the heartbeat itself is written by
// the executor; a run whose lock was lost stops here.
func (c *Context) Tick() error {
	if c.LockLost != nil && c.LockLost() {
		return ErrLockLost
	}
	return nil
}

// Result is the end of a run: the status (done or error), the summary of §6.11 and the error text.
type Result struct {
	Status  string
	Summary map[string]any
	Error   *string
}

// Execute executes one full run on the connection. Until the port of part 3 is in, it reads the snapshots that a run would
// read and changes nothing (a placeholder that keeps the protocol of the executor testable).
func Execute(db *zbxtopodb.Conn, c *Context) Result {
	rows, err := db.Query("SELECT COUNT(*) FROM topo_lld_snapshot", 1)
	if err != nil {
		e := err.Error()
		return Result{Status: "error", Summary: map[string]any{}, Error: &e}
	}
	c.Stage("closing")
	return Result{Status: "done", Summary: map[string]any{"snapshots_seen": rows[0][0].Int(), "port": "placeholder"}}
}
