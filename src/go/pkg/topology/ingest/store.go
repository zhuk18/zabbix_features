/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

// The port of IngestStore.php: the reads and writes of the model's records, with no rule of its own.

import (
	"encoding/json"
	"fmt"
	"sort"
	"strconv"
)

// The far port reasons of a device_link (TOPO_FAR_PORT_REASONS).
var FarPortReasons = []string{"port_unmatched", "port_shared_id", "lag_ambiguous", "manual", "fdb_mac_only", "lldp_cdp_ports_differ"}

func i64(v int64) string { return strconv.FormatInt(v, 10) }

func sqlInt(p *int64) string {
	if p == nil {
		return "NULL"
	}
	return i64(*p)
}

func (r *Run) sqlStr(p *string) string {
	if p == nil {
		return "NULL"
	}
	return r.DB.Quote(*p)
}

func (r *Run) exec(sql string) int {
	n, err := r.DB.Exec(sql)
	if err != nil {
		panic(runError{err})
	}
	return n
}

func (r *Run) query(sql string, ncols int) [][]fieldRow {
	rows, err := r.DB.Query(sql, ncols)
	if err != nil {
		panic(runError{err})
	}
	out := make([][]fieldRow, len(rows))
	for i, row := range rows {
		out[i] = make([]fieldRow, len(row))
		for j, f := range row {
			out[i][j] = fieldRow{S: f.S, Valid: f.Valid}
		}
	}
	return out
}

// fieldRow is a field of a row (zbxtopodb.Field, kept local to keep the rules apart from the C layer).
type fieldRow struct {
	S     string
	Valid bool
}

func (f fieldRow) Int() int64 {
	v, _ := strconv.ParseInt(f.S, 10, 64)
	return v
}

func (r *Run) lastInsertID() int64 {
	id, err := r.DB.LastInsertID()
	if err != nil {
		panic(runError{err})
	}
	return id
}

// Same is the comparison of the run for two decoded values: equal values of equal PHP types. Unlike `===` of PHP it
// does not compare the order of the keys of a map (PHP compares it: a stored JSON comes back in the order of MySQL,
// so PHP finds "changed" where nothing changed and writes the same value again; see the report of server/004).
func Same(a, b any) bool {
	switch x := a.(type) {
	case nil:
		return b == nil
	case map[string]any:
		y, ok := b.(map[string]any)
		if !ok {
			if l, isList := b.([]any); isList && len(l) == 0 && len(x) == 0 {
				return true // [] and [] in PHP
			}
			return false
		}
		if len(x) != len(y) {
			return false
		}
		for k, v := range x {
			w, ok := y[k]
			if !ok || !Same(v, w) {
				return false
			}
		}
		return true
	case []any:
		y, ok := b.([]any)
		if !ok {
			if m, isMap := b.(map[string]any); isMap && len(m) == 0 && len(x) == 0 {
				return true
			}
			return false
		}
		if len(x) != len(y) {
			return false
		}
		for i := range x {
			if !Same(x[i], y[i]) {
				return false
			}
		}
		return true
	case []string, []int64:
		return Encode(a) == Encode(b)
	}
	// scalars: an integer equals an integer of the same value, a float a float, a string the same string
	ka, va := scalarKind(a)
	kb, vb := scalarKind(b)
	return ka == kb && va == vb
}

func scalarKind(v any) (string, string) {
	switch t := v.(type) {
	case bool:
		if t {
			return "bool", "1"
		}
		return "bool", "0"
	case string:
		return "string", t
	case int:
		return "int", strconv.Itoa(t)
	case int64:
		return "int", strconv.FormatInt(t, 10)
	case float64:
		return "float", strconv.FormatFloat(t, 'g', -1, 64)
	case json.Number:
		if IsInt(t) {
			i, _ := t.Int64()
			return "int", strconv.FormatInt(i, 10)
		}
		f, _ := t.Float64()
		return "float", strconv.FormatFloat(f, 'g', -1, 64)
	case nil:
		return "null", ""
	}
	return fmt.Sprintf("%T", v), fmt.Sprint(v)
}

// FindPort is IngestStore::findPort.
func (r *Run) FindPort(device, ifIndex int64) (int64, bool) { return r.Data.FindPort(device, ifIndex) }

// NodeAttrs is IngestStore::nodeAttrs.
func (r *Run) NodeAttrs(id int64) Map { return r.Data.Attrs(id) }

// WriteAttrs writes the attributes only when they changed; true when written.
func (r *Run) WriteAttrs(id int64, attrs, before Map) bool {
	if Same(attrs, before) {
		return false
	}
	js := Encode(attrs)
	r.exec("UPDATE topo_nodes SET attrs=" + r.DB.Quote(js) + ",updated_at=" + i64(r.Now) + " WHERE id=" + i64(id))
	r.Data.NoteNodeAttrs(id, js)
	return true
}

// ValidateEdge: a physical_link joins two Ports, a device_link a Port to a Device; a device_link needs a known far_port_reason.
func (r *Run) ValidateEdge(typ string, src, dst int64, attrs Map) error {
	want := map[string][2]string{"physical_link": {"port", "port"}, "device_link": {"port", "device"}}
	w, ok := want[typ]
	if !ok {
		return fmt.Errorf("unknown edge type '%s'", typ)
	}
	ts, td := r.Data.NodeType(src), r.Data.NodeType(dst)
	if ts != w[0] || td != w[1] {
		q := func(s string) string {
			if s == "" {
				return "?"
			}
			return s
		}
		return fmt.Errorf("a %s joins a %s to a %s, got %s #%d -> %s #%d", typ, w[0], w[1], q(ts), src, q(td), dst)
	}
	if typ == "device_link" && attrs != nil {
		reason, _ := attrs["far_port_reason"].(string)
		known := false
		for _, k := range FarPortReasons {
			if k == reason && attrs["far_port_reason"] != nil {
				known = true
			}
		}
		if !known {
			return fmt.Errorf("a device_link needs a known far_port_reason, got %s", Encode(attrs["far_port_reason"]))
		}
	}
	return nil
}

// Port merge-upserts a Port by (device_id, if_index): overlay wins, the other attributes stay; soft keys only fill an empty value.
func (r *Run) Port(device, ifIndex int64, overlay Map, soft *OMap) int64 {
	if id, ok := r.FindPort(device, ifIndex); ok {
		before := r.NodeAttrs(id)
		attrs := union(overlay, before)
		if soft != nil {
			for _, k := range soft.Keys {
				v := soft.Vals[k]
				if v != nil && v != "" && emptyStr(before[k]) {
					attrs[k] = v
				}
			}
		}
		r.WriteAttrs(id, attrs, before)
		return id
	}
	attrs := union(overlay, Map{"if_index": ifIndex, "name": "", "if_type": "physical", "mac": nil, "speed": nil,
		"admin_status": "up", "oper_status": "up", "learned_macs": []any{}, "pseudo": false})
	if soft != nil {
		for _, k := range soft.Keys {
			v := soft.Vals[k]
			if v != nil && v != "" && emptyStr(attrs[k]) {
				attrs[k] = v
			}
		}
	}
	js := Encode(attrs)
	r.exec("INSERT INTO topo_nodes (type,device_id,attrs,created_at,updated_at) VALUES ('port'," + i64(device) + "," + r.DB.Quote(js) + "," + i64(r.Now) + "," + i64(r.Now) + ")")
	r.incSummary("ports_created")
	id := r.lastInsertID()
	d := device
	r.Data.NoteNodeInserted(id, "port", &d, js)
	return id
}

// union is `$a + $b` of PHP arrays.
func union(a, b Map) Map {
	out := make(Map, len(a)+len(b))
	for k, v := range b {
		out[k] = v
	}
	for k, v := range a {
		out[k] = v
	}
	return out
}

// emptyStr is `($x ?? ”) === ”`.
func emptyStr(v any) bool {
	if v == nil {
		return true
	}
	s, ok := v.(string)
	return ok && s == ""
}

// Observation upserts the observation of a claim; nothing is written when nothing changed. It gives the id.
func (r *Run) Observation(itemid int64, ref string, localPortID *int64, remoteKey string, remoteAttrs Map, outcome string, edgeID, deviceID *int64,
	seenAt int64, precision, farPortReason *string, precisionLower bool) int64 {
	attrsJSON := Encode(remoteAttrs)
	lower := int64(0)
	if precisionLower {
		lower = 1
	}
	eq := func(a, b *int64) bool { return (a == nil && b == nil) || (a != nil && b != nil && *a == *b) }
	eqs := func(a, b *string) bool { return (a == nil && b == nil) || (a != nil && b != nil && *a == *b) }
	if row := r.Data.ObservationOf(itemid, ref, remoteKey); row != nil {
		if outcome == "old_snapshot" {
			deviceID = row.DeviceID
		}
		same := Same(DecodeAny(row.RemoteAttrs), any(remoteAttrs)) && row.Outcome == outcome && eq(row.LocalPortID, localPortID) && eq(row.EdgeID, edgeID) &&
			eq(row.DeviceID, deviceID) && eqs(row.LinkPrecision, precision) && eqs(row.FarPortReason, farPortReason) && row.PrecisionLower == lower && row.LastSeen == seenAt
		if !same {
			r.exec("UPDATE topo_observations SET local_port_id=" + sqlInt(localPortID) + ",remote_attrs=" + r.DB.Quote(attrsJSON) + ",outcome=" + r.DB.Quote(outcome) +
				",edge_id=" + sqlInt(edgeID) + ",device_id=" + sqlInt(deviceID) + ",link_precision=" + r.sqlStr(precision) + ",far_port_reason=" + r.sqlStr(farPortReason) +
				",precision_lower=" + i64(lower) + ",last_seen=" + i64(seenAt) + " WHERE id=" + i64(row.ID))
			r.Data.NoteObservation(&ObsRow{ID: row.ID, ItemID: itemid, LocalPortRef: ref, RemoteKey: remoteKey, LocalPortID: localPortID, RemoteAttrs: attrsJSON,
				Outcome: outcome, EdgeID: edgeID, DeviceID: deviceID, LinkPrecision: precision, FarPortReason: farPortReason, PrecisionLower: lower, LastSeen: seenAt})
		}
		return row.ID
	}
	r.exec("INSERT INTO topo_observations (itemid,local_port_ref,local_port_id,remote_key,remote_attrs,outcome,edge_id,device_id,link_precision,far_port_reason,precision_lower,first_seen,last_seen) VALUES (" +
		i64(itemid) + "," + r.DB.Quote(ref) + "," + sqlInt(localPortID) + "," + r.DB.Quote(remoteKey) + "," + r.DB.Quote(attrsJSON) + "," + r.DB.Quote(outcome) + "," +
		sqlInt(edgeID) + "," + sqlInt(deviceID) + "," + r.sqlStr(precision) + "," + r.sqlStr(farPortReason) + "," + i64(lower) + "," + i64(seenAt) + "," + i64(seenAt) + ")")
	id := r.lastInsertID()
	r.Data.NoteObservation(&ObsRow{ID: id, ItemID: itemid, LocalPortRef: ref, RemoteKey: remoteKey, LocalPortID: localPortID, RemoteAttrs: attrsJSON,
		Outcome: outcome, EdgeID: edgeID, DeviceID: deviceID, LinkPrecision: precision, FarPortReason: farPortReason, PrecisionLower: lower, LastSeen: seenAt})
	return id
}

// DecodeAny is json_decode($text, true) as any (a list or a map); nil for "" or invalid text.
func DecodeAny(text string) any {
	v := Decode(text)
	if v == nil {
		return nil
	}
	return v
}

// Promote: the Device represents the Host or Proxy node (1:1); false when either side already has one.
func (r *Run) Promote(device, target int64, matchedBy string) bool {
	if t, _ := r.Data.OwnerOf(device); t != nil {
		return false
	}
	if r.Data.IsRepresented(target) {
		return false
	}
	r.exec("UPDATE topo_nodes SET represented_by_node_id=" + i64(target) + ",represented_by_matched_by=" + r.DB.Quote(matchedBy) + ",represented_by_at=" + i64(r.Now) +
		" WHERE id=" + i64(device) + " AND type='device'")
	r.Data.NoteOwner(device, target, matchedBy)
	return true
}

// FindOrCreateHostNode: the Host pointer node of a hostid.
func (r *Run) FindOrCreateHostNode(hostid string) int64 {
	rows := r.query("SELECT id FROM topo_nodes WHERE type='host' AND host_ref="+r.DB.Quote(hostid), 1)
	if len(rows) > 0 {
		return rows[0][0].Int()
	}
	r.exec("INSERT INTO topo_nodes (type,host_ref,attrs,created_at,updated_at) VALUES ('host'," + r.DB.Quote(hostid) + ",'{}'," + i64(r.Now) + "," + i64(r.Now) + ")")
	id := r.lastInsertID()
	r.Data.NoteNodeInserted(id, "host", nil, "{}")
	return id
}

// OtherLinks: the physical links on either port, other than the (a,b) pair, split by provenance.
func (r *Run) OtherLinks(a, b int64) (manual, discovered []int64) {
	rows := r.query(fmt.Sprintf("SELECT id,src_id,dst_id,attrs FROM topo_edges WHERE type='physical_link' AND (src_id IN (%d,%d) OR dst_id IN (%d,%d)) ORDER BY id", a, b, a, b), 4)
	want := []int64{a, b}
	sort.Slice(want, func(i, j int) bool { return want[i] < want[j] })
	for _, e := range rows {
		pair := []int64{e[1].Int(), e[2].Int()}
		sort.Slice(pair, func(i, j int) bool { return pair[i] < pair[j] })
		if pair[0] == want[0] && pair[1] == want[1] {
			continue
		}
		attrs := DecodeMap(e[3].S)
		via, ok := attrs["discovered_via"]
		if !ok || via == nil || via == "manual" {
			manual = append(manual, e[0].Int())
		} else if pair[0] == a || pair[1] == a {
			discovered = append(discovered, e[0].Int())
		}
	}
	return manual, discovered
}

// ConfirmLower: a device-level sighting confirms a port-level link at lower precision: last_seen_* advance, last_seen_port does not.
func (r *Run) ConfirmLower(edgeID, reporterPort, seenAt int64) {
	rows := r.query("SELECT src_id,dst_id,attrs FROM topo_edges WHERE id="+i64(edgeID), 3)
	if len(rows) == 0 {
		return
	}
	before := DecodeMap(rows[0][2].S)
	attrs := copyMap(before)
	if _, ok := attrs["last_seen_port"]; !ok {
		attrs["last_seen_port"] = Int(attrs["last_seen"])
	}
	side := "last_seen_dst"
	if reporterPort == rows[0][0].Int() {
		side = "last_seen_src"
	}
	attrs[side] = max64(Int(attrs[side]), seenAt)
	attrs["last_seen"] = max64(Int(attrs["last_seen_src"]), Int(attrs["last_seen_dst"]))
	if !Same(attrs, before) {
		js := Encode(attrs)
		r.exec("UPDATE topo_edges SET attrs=" + r.DB.Quote(js) + " WHERE id=" + i64(edgeID))
		r.Data.NoteEdgeAttrs(edgeID, js)
	}
}

func max64(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}

// incSummary is `$summary[k]++`.
func (r *Run) incSummary(k string) {
	r.Summary.Set(k, Int(r.Summary.Get(k))+1)
}
