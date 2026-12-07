/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

import "golang.zabbix.com/agent2/pkg/zbxtopodb"

// Run is the state of one run (IngestRun.php): what the closures of ingest.php and the step modules share.
type Run struct {
	DB   *zbxtopodb.Conn
	Ctx  *Context
	Now  int64
	QKey string // the quoted name of the column `key` of topo_identity_keys

	Summary             *OMap
	DuplicateCandidates map[int64]map[string]Map // Device id => key => entry
	ChassisChanges      map[int64][2]string
	PortScope           map[int64]map[int64]*ScopeDevice // nil until loaded (IngestIdentify::loadPortScope)
	PortChassisClaims   map[string][]Map
	PassBDone           map[string]string
	ReporterByAddress   map[string]map[string]map[int64]bool
	ReporterDeviceOf    map[int64]int64
	LinkCandidates      []Map
	NeighborSnapshots   []Map
	FailedHosts         map[int64]bool
	FrozenItemids       map[int64]bool
	FreshSeconds        int64
	PortNeighborsMax    int64
	LimitedPorts        map[int64]map[int64]int64
	RunSegments         map[int64]string

	Data *Data

	allowedAges map[int64]int64
	pseudoSeen  map[int64]*pseudoSeen
	dec         *Decisions
}

// ScopeDevice is one Device of $port_scope: its addresses and its name.
type ScopeDevice struct {
	Addrs map[string]bool
	Name  string
}

// NewRun makes the state of a run (the defaults of IngestRun).
func NewRun(db *zbxtopodb.Conn, ctx *Context) *Run {
	q := "`key`"
	if zbxtopodb.IsPostgreSQL() {
		q = `"key"`
	}
	r := &Run{DB: db, Ctx: ctx, Now: ctx.Now, QKey: q, Summary: NewOMap(),
		DuplicateCandidates: map[int64]map[string]Map{}, ChassisChanges: map[int64][2]string{}, PortChassisClaims: map[string][]Map{},
		PassBDone: map[string]string{}, ReporterByAddress: map[string]map[string]map[int64]bool{}, ReporterDeviceOf: map[int64]int64{},
		FailedHosts: map[int64]bool{}, FrozenItemids: map[int64]bool{}, FreshSeconds: 604800, PortNeighborsMax: 32,
		LimitedPorts: map[int64]map[int64]int64{}, RunSegments: map[int64]string{}, allowedAges: map[int64]int64{}}
	r.Data = &Data{run: r}
	return r
}
