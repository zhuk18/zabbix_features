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
	"fmt"
	"os"
	"sort"
	"strconv"
	"time"

	"golang.zabbix.com/agent2/pkg/topology/normalize"
	"golang.zabbix.com/agent2/pkg/zbxtopodb"
)

// ErrLockLost stops a run whose lock was taken by another run (its heartbeat timed out).
var ErrLockLost = errors.New("the run lock was taken by another run (the heartbeat timed out); this run stops")

// Context is what the executor gives a run: the clock of the run and the check of its lock.
type Context struct {
	Now       int64
	LockLost  func() bool
	Stages    map[string]float64
	stage     string
	stageAt   time.Time
	StartedAt time.Time
	PassAOnly bool // server/004: stop after pass A (the comparison of pass A)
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

// Tick is the place of a heartbeat check in a loop of the run (PHP ingest_tick()).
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
	Summ    *OMap
	Error   *string
}

func (r *Run) tick() {
	if err := r.Ctx.Tick(); err != nil {
		panic(runError{err})
	}
}

// inTx runs one step of a reporter in its own transaction; a failure rolls back and invalidates the read-once data (IngestDb::$on_rollback).
func (r *Run) inTx(step func() StepResult) (res StepResult, err error) {
	if e := r.DB.Begin(); e != nil {
		return StepResult{}, e
	}
	defer func() {
		if p := recover(); p != nil {
			re, ok := p.(runError)
			if !ok {
				re = runError{fmt.Errorf("%v", p)}
			}
			_ = r.DB.Rollback()
			r.Data.Invalidate()
			err = re.err
		}
	}()
	res = step()
	if res.OK {
		if e := r.DB.Commit(); e != nil {
			return res, e
		}
	} else {
		_ = r.DB.Rollback()
		r.Data.Invalidate()
	}
	return res, nil
}

// initSummary: the run summary with the keys of ingest.php, in its order.
func (r *Run) initSummary(freshWarning *string) {
	s := r.Summary
	for _, k := range []string{"devices_created", "devices_updated", "ports_created", "links_created", "pseudo_ports_converted", "pseudo_ports_ambiguous",
		"pseudo_ports_move_failed", "pseudo_ports_kept_manual", "pseudo_ports_removed"} {
		s.Set(k, int64(0))
	}
	s.Set("pseudo_ports", []any{})
	s.Set("pseudo_ports_reindexed", int64(0))
	s.Set("reporters_processed", int64(0))
	s.Set("reporters_skipped", NewOMap())
	s.Set("reporters_skipped_list", []any{})
	s.Set("identity_keys_built", om("devices", int64(0), "keys", int64(0), "skipped", []any{}))
	s.Set("identity_keys_orphaned", int64(0))
	s.Set("reporters_failed", om("count", int64(0), "list", []any{}))
	s.Set("snapshots_ignored_type_mismatch", int64(0))
	s.Set("snapshots_old", []any{})
	s.Set("hosts_ports_disagree", om("count", int64(0), "list", []any{}))
	s.Set("ports_index_followed", int64(0))
	s.Set("ports_index_dropped", int64(0))
	s.Set("snapshots_total", om("snapshots", int64(0), "snapshot_rows", int64(0), "snapshot_bytes", int64(0)))
	s.Set("fresh_seconds", r.FreshSeconds)
	s.Set("freshness_warning", anyOf(freshWarning))
	obs := NewOMap()
	for _, k := range []string{"applied", "device_only", "shadowed", "conflict", "ambiguous", "old_snapshot", "port_limit", "local_port_unresolved"} {
		obs.Set(k, int64(0))
	}
	s.Set("observations", obs)
	for _, k := range []string{"links_superseded", "links_revived", "ports_ambiguous", "links_ports_differ", "manual_links_contradicted", "manual_links_accepted_deleted",
		"associations_orphaned_cleared", "observations_removed", "links_device_level"} {
		s.Set(k, int64(0))
	}
	s.Set("rows_identity_invalid", NewOMap())
	s.Set("rows_chassis_invalid", NewOMap())
	s.Set("rows_no_identity", om("count", int64(0), "by_rule", NewOMap()))
	s.Set("rows_duplicate_claim", om("count", int64(0), "by_rule", NewOMap()))
	s.Set("rows_local_port_unresolved", om("count", int64(0), "by_reason", om("name_on_several_ports", int64(0), "if_index_missing", int64(0), "no_ports", int64(0), "name_not_found", int64(0)), "by_rule", NewOMap()))
	s.Set("identity_keys_shared", om("count", int64(0), "list", []any{}))
	s.Set("macs_shared", om("count", int64(0), "list", []any{}))
	s.Set("hosts_associated_by_mac", om("count", int64(0), "list", []any{}))
	s.Set("hosts_duplicate_transport", []any{})
	s.Set("links_refined", int64(0))
	s.Set("device_level_reasons", NewOMap())
}

func (r *Run) globalMacro(name string) *string {
	rows, err := r.DB.Query("SELECT value FROM globalmacro WHERE macro="+r.DB.Quote(name), 1)
	if err != nil || len(rows) == 0 {
		return nil
	}
	v := rows[0][0].S
	return &v
}

func (r *Run) skip(reason string, hostid int64, host string) {
	m := r.Summary.Get("reporters_skipped").(*OMap)
	m.Set(reason, Int(m.Get(reason))+1)
	if hostid != 0 {
		r.Summary.Set("reporters_skipped_list", append(r.Summary.Get("reporters_skipped_list").([]any), om("hostid", hostid, "host", host, "reason", reason)))
	}
}

// Execute executes one full run on the connection.
func Execute(db *zbxtopodb.Conn, c *Context) (res Result) {
	r := NewRun(db, c)
	defer func() {
		if p := recover(); p != nil {
			e := fmt.Sprint(p)
			if re, ok := p.(runError); ok {
				e = re.err.Error()
			}
			res = Result{Status: "error", Summary: map[string]any{}, Summ: r.Summary, Error: &e}
		}
	}()
	var w *string
	r.FreshSeconds, w = FreshSecondsOf(r.globalMacro(FreshMacro))
	if w != nil {
		fmt.Fprintln(os.Stderr, "WARNING: "+*w)
	}
	var lw *string
	r.PortNeighborsMax, lw = PortNeighborsMaxOf(r.globalMacro(PortNeighborsMacro))
	if lw != nil {
		fmt.Fprintln(os.Stderr, "WARNING: "+*lw)
	}
	r.initSummary(w)

	r.ReindexPseudoPorts()
	reporters, _ := r.LoadReporters()
	r.BuildIdentityKeys()
	r.LoadDecisions()

	// §6.5: the reporters in hostid order (the keys of a unit other than '' after; release 1 writes only the unit '')
	keys := make([]ReporterKey, 0, len(reporters))
	for k := range reporters {
		keys = append(keys, k)
	}
	sort.Slice(keys, func(i, j int) bool {
		a, b := reporters[keys[i]], reporters[keys[j]]
		if a.HostID != b.HostID {
			return a.HostID < b.HostID
		}
		return a.Unit < b.Unit
	})

	ownOf := map[ReporterKey]*Own{}
	claimants := map[string][]int64{}
	var claimOrder []string
	for _, k := range keys {
		r.tick()
		own := r.ReporterOwn(reporters[k])
		ownOf[k] = own
		if own.Skip != "" || own.LookupKey == nil {
			continue
		}
		if _, ok := claimants[*own.LookupKey]; !ok {
			claimOrder = append(claimOrder, *own.LookupKey)
		}
		claimants[*own.LookupKey] = appendUnique(claimants[*own.LookupKey], reporters[k].HostID)
	}
	claimed := map[string]bool{}
	claimedHosts := map[string][]int64{}
	for _, k := range claimOrder {
		if len(claimants[k]) > 1 {
			claimed[k] = true
			claimedHosts[k] = claimants[k]
		}
	}
	keyShared := map[ReporterKey]*Resolution{}
	for _, k := range keys {
		r.tick()
		own := ownOf[k]
		if own.Skip != "" || own.LookupKey == nil || claimed[*own.LookupKey] {
			continue
		}
		hid := strconv.FormatInt(reporters[k].HostID, 10)
		if len(r.query("SELECT 1 FROM topo_nodes h JOIN topo_nodes d ON d.represented_by_node_id=h.id WHERE h.type='host' AND h.host_ref="+r.DB.Quote(hid), 1)) > 0 {
			continue
		}
		raw := ""
		if own.LookupRaw != nil {
			raw = *own.LookupRaw
		}
		kind := own.LookupKind
		if kind == "chassis_id" {
			kind = ""
		}
		if m := r.ResolveDevice(&Lookup{Key: *own.LookupKey, Raw: raw, Kind: kind}, true, nil); m != nil && m.Shared {
			keyShared[k] = m
		}
	}

	// Accept discovery (task 158): the accepted manual links go at the start of a full run; the orphaned associations are cleared (task 160)
	if _, err := r.inTx(func() StepResult {
		r.Summary.Set("manual_links_accepted_deleted", r.DeleteAcceptedManualLinks())
		r.Summary.Set("associations_orphaned_cleared", r.ClearOrphanedAssociations())
		return StepResult{OK: true}
	}); err != nil {
		panic(runError{fmt.Errorf("Cannot delete the accepted manual links: %v", err)})
	}

	c.Stage("self")
	type identified struct {
		key ReporterKey
		res StepResult
	}
	var ident []identified
	identOf := map[ReporterKey]StepResult{}
	reporterSeen := map[int64]int64{}
	for _, k := range keys {
		r.tick()
		rp := reporters[k]
		fmt.Printf("--- %s (LLD snapshots) ---\n", rp.Host)
		res, err := r.inTx(func() StepResult { return r.ReporterIdentity(rp, ownOf[k], claimed, keyShared[k] != nil) })
		switch {
		case err != nil:
			fmt.Fprintf(os.Stderr, "ERROR: failed to ingest the identity of '%s': %v\n", rp.Host, err)
			r.skip("error", 0, "")
			r.NoteFailedReporter(rp.HostID, rp, "identity", err.Error())
		case res.OK:
			ident = append(ident, identified{k, res})
			identOf[k] = res
			reporterSeen[rp.HostID] = ownOf[k].Seen
			if m := keyShared[k]; m != nil {
				r.NoteShared(m.Kind, m.Raw, m.IDs)
			}
		default:
			r.skip(res.Reason, rp.HostID, rp.Host)
		}
	}
	for _, id := range ident {
		r.tick()
		own := ownOf[id.key]
		hostid := reporters[id.key].HostID
		r.ReporterDeviceOf[hostid] = id.res.DeviceID
		if own.MgmtIP != nil {
			if t := normalize.IPText(*own.MgmtIP); t != nil && normalize.CountsAsIdentity(*t) {
				if r.ReporterByAddress[own.Segment] == nil {
					r.ReporterByAddress[own.Segment] = map[string]map[int64]bool{}
				}
				if r.ReporterByAddress[own.Segment][*t] == nil {
					r.ReporterByAddress[own.Segment][*t] = map[int64]bool{}
				}
				r.ReporterByAddress[own.Segment][*t][hostid] = true
			}
		}
	}
	// reporters_share_key (§6.7.5)
	keyOfHost := map[int64]ReporterKey{}
	for _, k := range keys {
		keyOfHost[reporters[k].HostID] = k
	}
	for _, ck := range claimOrder {
		hosts, ok := claimedHosts[ck]
		if !ok {
			continue
		}
		var devices []int64
		var firstHost int64 = -1
		for _, h := range hosts {
			if res, ok := identOf[keyOfHost[h]]; ok {
				if firstHost < 0 {
					firstHost = h
				}
				devices = appendUnique(devices, res.DeviceID)
			}
		}
		if firstHost < 0 {
			firstHost = hosts[0]
		}
		first := ownOf[keyOfHost[firstHost]]
		raw := ""
		if first.LookupRaw != nil {
			raw = *first.LookupRaw
		}
		for _, one := range devices {
			for _, other := range devices {
				if one != other {
					o := other
					r.NoteDuplicate(one, &o, "reporters_share_key", first.LookupKind, raw)
				}
			}
		}
		if len(devices) > 1 {
			r.NoteShared(first.LookupKind, raw, devices)
		}
	}
	// reporter_key_shared and reporter_cdp_key
	for _, id := range ident {
		r.tick()
		own := ownOf[id.key]
		dev := id.res.DeviceID
		if own.LookupKey == nil || claimed[*own.LookupKey] {
			continue
		}
		var others []int64
		for _, h := range r.KeyHolders(*own.LookupKey, false) {
			if h != dev {
				others = append(others, h)
			}
		}
		if len(others) > 1 {
			raw := ""
			if own.LookupRaw != nil {
				raw = *own.LookupRaw
			}
			for _, o := range others {
				oo, dd := o, dev
				r.NoteDuplicate(dev, &oo, "reporter_key_shared", own.LookupKind, raw)
				r.NoteDuplicate(o, &dd, "reporter_key_shared", own.LookupKind, raw)
			}
		}
	}
	for _, id := range ident {
		r.tick()
		own := ownOf[id.key]
		dev := id.res.DeviceID
		if own.CDPKey == nil || r.Data.DeviceHoldsKey(dev, *own.CDPKey) {
			continue
		}
		var others []int64
		for _, h := range r.KeyHolders(*own.CDPKey, false) {
			if h != dev {
				others = append(others, h)
			}
		}
		if len(others) == 1 {
			name := ""
			if own.CDPName != nil {
				name = *own.CDPName
			}
			o, d := others[0], dev
			r.NoteDuplicate(dev, &o, "reporter_cdp_key", "cdp_key", name)
			r.NoteDuplicate(others[0], &d, "reporter_cdp_key", "cdp_key", name)
		}
	}
	// pass A step 2
	var passB []identified
	for _, id := range ident {
		r.tick()
		rp := reporters[id.key]
		if _, err := r.inTx(func() StepResult { return r.ReporterTables(rp, id.res.DeviceID) }); err != nil {
			fmt.Fprintf(os.Stderr, "ERROR: failed to ingest the ports of '%s': %v\n", rp.Host, err)
			r.skip("error", 0, "")
			r.NoteFailedReporter(rp.HostID, rp, "tables", err.Error())
			continue
		}
		passB = append(passB, id)
	}
	_ = reporterSeen
	if c.PassAOnly {
		c.Stage("closing")
		return Result{Status: "done", Summary: map[string]any{}, Summ: r.Summary}
	}
	panic(runError{errors.New("pass B and the closing work are not ported yet (server/004 part 3)")})
}

func appendUnique(list []int64, v int64) []int64 {
	for _, x := range list {
		if x == v {
			return list
		}
	}
	return append(list, v)
}

// DeleteAcceptedManualLinks: the manual links that the operator accepted discovery for go at the start of a full run (§9.6).
func (r *Run) DeleteAcceptedManualLinks() int64 {
	rows := r.query("SELECT id FROM topo_edges WHERE type IN ('physical_link','device_link') AND (JSON_EXTRACT(attrs,'$.accepted_at') IS NOT NULL)"+
		" AND COALESCE(JSON_UNQUOTE(JSON_EXTRACT(attrs,'$.discovered_via')),'manual')='manual' ORDER BY id", 1)
	for _, row := range rows {
		r.tick()
		r.exec("DELETE FROM topo_edges WHERE id=" + row[0].S)
	}
	r.Data.InvalidateEdges()
	return int64(len(rows))
}

// ClearOrphanedAssociations: the provenance of an association whose Host or Proxy was deleted (task 160).
func (r *Run) ClearOrphanedAssociations() int64 {
	n := r.query("SELECT COUNT(*) FROM topo_nodes WHERE type='device' AND represented_by_node_id IS NULL AND (represented_by_matched_by IS NOT NULL OR represented_by_at IS NOT NULL)", 1)[0][0].Int()
	if n > 0 {
		r.exec("UPDATE topo_nodes SET represented_by_matched_by=NULL,represented_by_at=NULL WHERE type='device' AND represented_by_node_id IS NULL AND (represented_by_matched_by IS NOT NULL OR represented_by_at IS NOT NULL)")
		r.Data.Invalidate()
	}
	return n
}
