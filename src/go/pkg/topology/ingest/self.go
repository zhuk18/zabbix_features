/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

// The port of IngestSelf.php: the step "Self" (model §6.0, §6.4, §6.6) and the loading of the usable snapshots (§6.2).

import (
	"fmt"
	"sort"
	"strconv"

	"golang.zabbix.com/agent2/pkg/topology/normalize"
)

// The topology types of a rule.
const (
	TypePorts       = 1
	TypeNeighbors   = 2
	TypeLearnedMacs = 3
	TypeLag         = 4
	TypeDevice      = 5
)

// Snapshot is one usable snapshot of a reporter.
type Snapshot struct {
	ItemID   int64
	Clock    int64
	Rows     []Map
	Old      bool
	RowsHash string
	Trapper  bool
}

// Reporter is a host (and unit) with usable snapshots.
type Reporter struct {
	HostID    int64
	Unit      string
	Host      string
	Name      string
	Snapshots map[int][]*Snapshot
}

func (rp *Reporter) types() []int {
	var t []int
	for k := range rp.Snapshots {
		t = append(t, k)
	}
	sort.Ints(t)
	return t
}

// ReporterKey is the key of a reporter: the hostid, or "<hostid>|<unit>".
type ReporterKey string

// LoadReporters reads the usable snapshots (§6.2): the reporters in the order of the statement.
func (r *Run) LoadReporters() (map[ReporterKey]*Reporter, []ReporterKey) {
	rows := r.query("SELECT s.itemid,s.hostid,s.unit,s.topology_type,s.clock,s.rows_hash,s.rows_json,COALESCE((SELECT tp.kind FROM topology_prototype tp WHERE tp.itemid=i.itemid AND tp.discover=0),0) AS rule_kind,i.type AS rule_type,"+
		"i.status AS rule_status,h.status AS host_status,h.host,h.name AS host_name"+
		" FROM topo_lld_snapshot s JOIN items i ON i.itemid=s.itemid JOIN hosts h ON h.hostid=s.hostid ORDER BY s.hostid,s.unit,s.topology_type,s.itemid", 13)
	reporters := map[ReporterKey]*Reporter{}
	var order []ReporterKey
	type tkey struct {
		key    ReporterKey
		typ    int
		source string
	}
	transports := map[tkey]map[string][]int64{}
	var tkeys []tkey
	total := r.Summary.Get("snapshots_total").(*OMap)
	for _, row := range rows {
		itemid := row[0].Int()
		if row[9].Int() != 0 || row[10].Int() != 0 {
			continue
		}
		typ := int(row[3].Int())
		if row[3].Int() != row[7].Int() {
			r.incSummary("snapshots_ignored_type_mismatch")
			fmt.Printf("SKIP: snapshot of rule #%d was written for topology type %s but the rule now has topology type %s\n", itemid, row[3].S, row[7].S)
			continue
		}
		decoded, isList := Decode(row[6].S).([]any)
		dm, isMap := Decode(row[6].S).(map[string]any)
		total.Set("snapshots", Int(total.Get("snapshots"))+1)
		total.Set("snapshot_bytes", Int(total.Get("snapshot_bytes"))+int64(len(row[6].S)))
		var items []any
		switch {
		case isList:
			items = decoded
		case isMap:
			for _, k := range sortedKeysOf(dm) {
				items = append(items, dm[k])
			}
		}
		total.Set("snapshot_rows", Int(total.Get("snapshot_rows"))+int64(len(items)))
		if !isList && !isMap {
			fmt.Printf("SKIP: snapshot of rule #%d holds invalid JSON\n", itemid)
			continue
		}
		var normalized []Map
		for _, it := range items {
			m, ok := it.(map[string]any)
			var problem string
			var out Map
			if ok {
				out, problem = normalize.Row(m)
			} else {
				problem = "not an object"
			}
			if out == nil {
				r.incNested("rows_identity_invalid", itemid)
				fmt.Printf("SKIP: a row of rule #%d has an identity that cannot be normalized (%s)\n", itemid, problem)
				continue
			}
			if _, ok := out["chassis_invalid"]; ok {
				delete(out, "chassis_invalid")
				r.incNested("rows_chassis_invalid", itemid)
			}
			normalized = append(normalized, out)
		}
		hostid := row[1].Int()
		unit := row[2].S
		key := ReporterKey(strconv.FormatInt(hostid, 10))
		if unit != "" {
			key = ReporterKey(strconv.FormatInt(hostid, 10) + "|" + unit)
		}
		if reporters[key] == nil {
			reporters[key] = &Reporter{HostID: hostid, Unit: unit, Host: row[11].S, Name: row[12].S, Snapshots: map[int][]*Snapshot{}}
			order = append(order, key)
		}
		allowed := r.FreshSeconds
		if typ == TypeNeighbors {
			allowed = r.AllowedAge(itemid)
		}
		clock := row[4].Int()
		old := typ == TypeNeighbors && clock < r.Now-allowed
		if old {
			o := NewOMap()
			o.Set("hostid", hostid)
			o.Set("itemid", itemid)
			o.Set("clock", clock)
			o.Set("allowed_age", allowed)
			r.Summary.Set("snapshots_old", append(r.Summary.Get("snapshots_old").([]any), o))
		}
		reporters[key].Snapshots[typ] = append(reporters[key].Snapshots[typ], &Snapshot{ItemID: itemid, Clock: clock, Rows: normalized, Old: old, RowsHash: row[5].S, Trapper: row[8].Int() == 2})
		transport := "snmp"
		if row[8].Int() == 2 {
			transport = "trapper"
		}
		var sources []string
		if typ == TypeNeighbors {
			seen := map[string]bool{}
			for _, n := range normalized {
				s := "lldp"
				if normalize.Isset(n, "source") {
					s = Str(n["source"])
				}
				if !seen[s] {
					seen[s] = true
					sources = append(sources, s)
				}
			}
		} else {
			sources = []string{""}
		}
		for _, s := range sources {
			tk := tkey{key, typ, s}
			if transports[tk] == nil {
				transports[tk] = map[string][]int64{}
				tkeys = append(tkeys, tk)
			}
			transports[tk][transport] = append(transports[tk][transport], itemid)
		}
	}
	for _, tk := range tkeys {
		if len(transports[tk]) > 1 {
			o := NewOMap()
			o.Set("hostid", reporters[tk.key].HostID)
			o.Set("host", reporters[tk.key].Host)
			o.Set("topology_type", int64(tk.typ))
			o.Set("source", tk.source)
			bt := NewOMap()
			for _, t := range []string{"snmp", "trapper"} {
				if ids, ok := transports[tk][t]; ok {
					bt.Set(t, ids)
				}
			}
			o.Set("itemids", bt)
			r.Summary.Set("hosts_duplicate_transport", append(r.Summary.Get("hosts_duplicate_transport").([]any), o))
		}
	}
	return reporters, order
}

func sortedKeysOf(m map[string]any) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

// incNested is `$summary[$name][$itemid] = ($summary[$name][$itemid] ?? 0) + 1` (a map by itemid).
func (r *Run) incNested(name string, itemid int64) {
	m, ok := r.Summary.Get(name).(*OMap)
	if !ok {
		m = NewOMap()
		r.Summary.Set(name, m)
	}
	k := strconv.FormatInt(itemid, 10)
	m.Set(k, Int(m.Get(k))+1)
}

// AllowedAge: the allowed age of the snapshot of a rule (§6.2 2.96), read once per run per rule.
func (r *Run) AllowedAge(itemid int64) int64 {
	if a, ok := r.allowedAges[itemid]; ok {
		return a
	}
	a := AllowedAgeOf(r.RuleBase(itemid), r.FreshSeconds)
	r.allowedAges[itemid] = a
	return a
}

// Own is the own identity of a reporter (reporterOwn).
type Own struct {
	Skip          string
	ChassisValues []string
	Seen          int64
	LocChassis    *string
	MgmtIP        *string
	Segment       string
	LocKey        *string
	CDPKey        *string
	CDPName       *string
	Sysname       *string
	SysCap        *string
	LookupKey     *string
	LookupKind    string
	LookupRaw     *string
}

type orderedSet struct {
	keys []string
	vals map[string]*string
}

func (s *orderedSet) put(k string, v *string) {
	if s.vals == nil {
		s.vals = map[string]*string{}
	}
	if _, ok := s.vals[k]; !ok {
		s.keys = append(s.keys, k)
	}
	s.vals[k] = v
}

func one(s *orderedSet) *string {
	if len(s.keys) == 1 {
		k := s.keys[0]
		return &k
	}
	return nil
}

func strp(s string) *string { return &s }

// ReporterOwn: the own identity that a reporter's snapshots and host give (§6.4 steps 2-4, 6, 7): no write.
func (r *Run) ReporterOwn(rp *Reporter) *Own {
	seg := r.SegmentOf(rp.HostID)
	var deviceChassis, cdpKeys, cdpNames, sysnames, sysCaps, chassisValues orderedSet
	for _, s := range rp.Snapshots[TypeDevice] {
		for _, row := range s.Rows {
			var rowChassis *[2]*string
			if !emptyStr(row["loc_chassis"]) {
				lc := Str(row["loc_chassis"])
				var t *string
				if normalize.Isset(row, "loc_chassis_type") {
					t = strp(Str(row["loc_chassis_type"]))
				}
				if ChassisKey(&lc, t, seg) != nil {
					rowChassis = &[2]*string{&lc, t}
				}
			}
			if !emptyStr(row["loc_cdp_device_id"]) {
				cdp := normalize.CDPDeviceID(Str(row["loc_cdp_device_id"]))
				if cdp[0] == "mac" && rowChassis == nil {
					m := cdp[1]
					rowChassis = &[2]*string{&m, strp("macAddress")}
				} else if cdp[0] == "key" {
					cdpKeys.put(cut300("cdp:"+seg+":"+cdp[1]), nil)
					c := ""
					if cl := normalize.Clean(Str(row["loc_cdp_device_id"])); cl != nil {
						c = *cl
					}
					cdpNames.put(c, nil)
				}
			}
			if rowChassis != nil {
				deviceChassis.put(*rowChassis[0], rowChassis[1])
			}
			if !emptyStr(row["loc_sysname"]) {
				sysnames.put(Str(row["loc_sysname"]), nil)
			}
			if !emptyStr(row["loc_sys_cap"]) {
				sysCaps.put(Str(row["loc_sys_cap"]), nil)
			}
		}
	}
	if len(deviceChassis.keys) > 0 {
		chassisValues = deviceChassis
	} else {
		for _, t := range rp.types() {
			for _, s := range rp.Snapshots[t] {
				for _, row := range s.Rows {
					if emptyStr(row["loc_chassis"]) {
						continue
					}
					lc := Str(row["loc_chassis"])
					var ty *string
					if normalize.Isset(row, "loc_chassis_type") {
						ty = strp(Str(row["loc_chassis_type"]))
					}
					if ChassisKey(&lc, ty, seg) == nil {
						continue
					}
					chassisValues.put(lc, ty)
				}
			}
		}
	}
	var seen int64
	first := true
	for _, t := range rp.types() {
		for _, s := range rp.Snapshots[t] {
			if first || s.Clock > seen {
				seen, first = s.Clock, false
			}
		}
	}
	own := &Own{ChassisValues: chassisValues.keys, Seen: seen, Segment: seg, CDPKey: one(&cdpKeys), CDPName: one(&cdpNames), Sysname: one(&sysnames), SysCap: one(&sysCaps), LookupKind: "chassis_id"}
	if len(chassisValues.keys) > 1 {
		own.Skip = "identity_ambiguous"
		return own
	}
	if len(chassisValues.keys) == 1 {
		own.LocChassis = strp(chassisValues.keys[0])
	}
	if f := r.query("SELECT ip FROM interface WHERE hostid="+i64(rp.HostID)+" AND type=2 AND useip=1 AND ip<>'' ORDER BY main DESC,interfaceid LIMIT 1", 1); len(f) > 0 && f[0][0].S != "" && f[0][0].S != "0" {
		own.MgmtIP = strp(f[0][0].S)
	}
	var lt *string
	if own.LocChassis != nil {
		lt = chassisValues.vals[*own.LocChassis]
	}
	own.LocKey = ChassisKey(own.LocChassis, lt, seg)
	if own.LocKey != nil {
		own.LookupKey, own.LookupRaw = own.LocKey, own.LocChassis
	} else if own.CDPKey != nil {
		own.LookupKey, own.LookupKind = own.CDPKey, "cdp_key"
		raw := ""
		if own.CDPName != nil {
			raw = *own.CDPName
		}
		own.LookupRaw = &raw
	}
	if own.LocChassis == nil && own.CDPKey == nil && own.MgmtIP == nil {
		own.Skip = "identity_missing"
	}
	return own
}

// StepResult is the result of a step of a reporter: ok (DeviceID, Segment) or skipped (Reason).
type StepResult struct {
	OK       bool
	Reason   string
	DeviceID int64
	Segment  string
}

func anyOf(p *string) any {
	if p == nil {
		return nil
	}
	return *p
}

// ReporterIdentity is pass A step 1: the reporter's Device (§6.4).
func (r *Run) ReporterIdentity(rp *Reporter, own *Own, claimed map[string]bool, keyShared bool) StepResult {
	label := rp.Host
	if own.Skip == "identity_ambiguous" {
		fmt.Printf("SKIP: reporter '%s' reports more than one loc_chassis (%s) — identity is ambiguous, not picking one\n", label, joinStrings(own.ChassisValues, ", "))
		return StepResult{Reason: "identity_ambiguous"}
	}
	var lookChassis, lookCDP *string
	if own.LocKey != nil && !claimed[*own.LocKey] {
		lookChassis = own.LocKey
	}
	if own.LocKey == nil && own.LookupKey != nil && !claimed[*own.LookupKey] {
		lookCDP = own.LookupKey
	}
	hostid := strconv.FormatInt(rp.HostID, 10)
	var deviceID int64
	found := false
	if f := r.query("SELECT d.id FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id WHERE d.type='device' AND h.host_ref="+r.DB.Quote(hostid)+" AND d.represented_by_matched_by='reporter_self'", 1); len(f) > 0 {
		deviceID, found = f[0][0].Int(), true
	} else if f := r.query("SELECT d.id FROM topo_nodes h JOIN topo_nodes d ON d.represented_by_node_id=h.id WHERE h.type='host' AND h.host_ref="+r.DB.Quote(hostid)+" LIMIT 1", 1); len(f) > 0 {
		deviceID, found = f[0][0].Int(), true
	}
	if !found {
		if own.Skip == "identity_missing" {
			fmt.Printf("SKIP: reporter '%s' has neither a loc_chassis nor an SNMP interface IP — nothing to make a Device of\n", label)
			return StepResult{Reason: "identity_missing"}
		}
		sys := any(rp.Name)
		if own.Sysname != nil {
			sys = *own.Sysname
		}
		in := Map{"chassis_id": anyOf(own.LocChassis), "mgmt_ip": anyOf(own.MgmtIP), "chassis_key": anyOf(lookChassis), "chassis_raw": anyOf(own.LocChassis),
			"own_cdp_key": anyOf(lookCDP), "own_cdp_raw": anyOf(own.LookupRaw), "sysname": sys, "vendor": "unknown"}
		d := r.Device(in, nil, own.Seen, true, nil, keyShared)
		if d == nil {
			panic(runError{fmt.Errorf("reporter '%s': no Device for its own identity", label)})
		}
		deviceID = *d
		r.RegisterKeys(deviceID, Map{"chassis_key": anyOf(own.LocKey)}, own.Seen, true)
		if own.LocKey != nil {
			r.exec("DELETE FROM topo_identity_keys WHERE device_id=" + i64(deviceID) + " AND kind='chassis' AND replaced=0 AND " + r.QKey + "<>" + r.DB.Quote(*own.LocKey))
		} else {
			r.exec("DELETE FROM topo_identity_keys WHERE device_id=" + i64(deviceID) + " AND kind='chassis' AND replaced=0")
		}
		r.Data.RefreshDeviceKeys(deviceID)
	} else {
		before := r.NodeAttrs(deviceID)
		attrs := copyMap(before)
		if own.LocChassis != nil && emptyStr(before["chassis_id"]) {
			attrs["chassis_id"] = *own.LocChassis
		}
		if own.LocKey != nil && r.Data.DeviceHasKind(deviceID, "chassis") && !r.Data.DeviceHoldsKey(deviceID, *own.LocKey) {
			r.NoteChassisChange(deviceID, *own.LocChassis, *own.LocKey)
		}
		r.RegisterKeys(deviceID, Map{"chassis_key": anyOf(own.LocKey)}, own.Seen, true)
		if own.MgmtIP != nil {
			attrs["mgmt_ip"] = *own.MgmtIP
		}
		r.WriteAttrs(deviceID, attrs, before)
	}
	r.OwnDeviceData(deviceID, own, own.Seen)
	r.LinkReporterSelf(deviceID, hostid, label)
	return StepResult{OK: true, DeviceID: deviceID, Segment: own.Segment}
}

func joinStrings(a []string, sep string) string {
	s := ""
	for i, x := range a {
		if i > 0 {
			s += sep
		}
		s += x
	}
	return s
}

// OwnDeviceData: sysname, sys_cap and the own CDP device ID key on the reporter's Device (§6.4 steps 6 and 8).
func (r *Run) OwnDeviceData(device int64, own *Own, seenAt int64) {
	before := r.NodeAttrs(device)
	attrs := copyMap(before)
	if own.Sysname != nil {
		attrs["sysname"] = *own.Sysname
	}
	if own.SysCap != nil {
		attrs["sys_cap"] = *own.SysCap
	}
	r.WriteAttrs(device, attrs, before)
	if own.CDPKey == nil || r.Data.DeviceHoldsKey(device, *own.CDPKey) {
		return
	}
	var others []int64
	for _, h := range r.KeyHolders(*own.CDPKey, false) {
		if h != device {
			others = append(others, h)
		}
	}
	r.exec("DELETE FROM topo_identity_keys WHERE device_id=" + i64(device) + " AND kind='cdp' AND replaced=0 AND " + r.QKey + "<>" + r.DB.Quote(*own.CDPKey))
	r.Data.RefreshDeviceKeys(device)
	if len(others) == 1 && !r.HasHost(others[0]) {
		return
	}
	r.InsertKey(device, *own.CDPKey, "cdp", seenAt, false)
	if len(others) > 0 {
		name := ""
		if own.CDPName != nil {
			name = *own.CDPName
		}
		r.NoteShared("cdp_key", name, append([]int64{device}, others...))
	}
}

// HasHost: the Device has a represented_by.
func (r *Run) HasHost(device int64) bool {
	f := r.query("SELECT represented_by_node_id FROM topo_nodes WHERE id="+i64(device), 1)
	return len(f) == 0 || f[0][0].Valid
}

// phpEmpty is empty($v).
func phpEmpty(v any) bool {
	switch t := v.(type) {
	case nil:
		return true
	case bool:
		return !t
	case string:
		return t == "" || t == "0"
	case map[string]any:
		return len(t) == 0
	case []any:
		return len(t) == 0
	}
	return Str(v) == "0"
}

// ReporterTables is pass A step 2: PORTS, LAG and LEARNED_MACS of one reporter (§6.5).
func (r *Run) ReporterTables(rp *Reporter, device int64) StepResult {
	snaps := rp.Snapshots
	usable, unchanged := PortSnapshots(snaps[TypePorts])
	if unchanged {
		d := r.Summary.Get("hosts_ports_disagree").(*OMap)
		d.Set("count", Int(d.Get("count"))+1)
		list := d.Get("list").([]any)
		if len(list) < 200 {
			o := NewOMap()
			o.Set("hostid", rp.HostID)
			o.Set("host", rp.Host)
			d.Set("list", append(list, o))
		}
	} else {
		r.FollowNames(device, usable)
		for _, s := range usable {
			for _, row := range s.Rows {
				ifIndex := Int(row["if_index"])
				overlay := Map{"if_index": ifIndex, "pseudo": false}
				name := row["name"]
				if emptyStr(name) {
					name = row["descr"]
					if name == nil {
						name = ""
					}
				}
				row["name"] = name
				for _, k := range []string{"name", "mac", "speed"} {
					if !emptyStr(row[k]) {
						overlay[k] = row[k]
					}
				}
				if _, ok := row["if_type"]; ok || !emptyStr(row["name"]) {
					overlay["if_type"] = IfType(Str(row["if_type"]), Str(row["name"]))
				}
				for _, k := range []string{"admin_status", "oper_status"} {
					if _, ok := row[k]; ok {
						overlay[k] = Status(Str(row[k]))
					}
				}
				if p, ok := r.Data.FindPort(device, ifIndex); ok && r.Data.LagMembers(p) > 0 {
					delete(overlay, "if_type")
				}
				port := r.Port(device, ifIndex, overlay, nil)
				taken := r.NodeAttrs(port)
				became := copyMap(taken)
				if taken["source"] == "manual" {
					became["source"] = "reported"
					delete(became, "interface_name")
				}
				if !emptyStr(row["alias"]) {
					became["alias"] = Str(row["alias"])
				} else {
					delete(became, "alias")
				}
				if !Same(became, taken) {
					r.WriteAttrs(port, became, taken)
				}
				pn := r.NodeAttrs(port)["name"]
				if !emptyStr(pn) {
					r.MergePseudoPort(device, port, Str(pn))
				}
			}
		}
	}
	if len(snaps[TypePorts]) > 0 && !unchanged {
		r.ConvertLeftoverPseudoPorts(device)
	}
	if len(snaps[TypeLag]) > 0 {
		var members []int64
		for _, s := range snaps[TypeLag] {
			for _, row := range s.Rows {
				member, lag := Int(row["if_index"]), Int(row["lag_if_index"])
				if member == lag {
					continue
				}
				lagPort := r.Port(device, lag, Map{"if_index": lag, "if_type": "lag", "pseudo": false}, nil)
				memberID := r.Port(device, member, Map{"if_index": member, "pseudo": false}, nil)
				r.exec(fmt.Sprintf("UPDATE topo_nodes SET lag_id=%d WHERE id=%d AND (lag_id IS NULL OR lag_id<>%d)", lagPort, memberID, lagPort))
				r.Data.RefreshDeviceLags(device)
				members = append(members, memberID)
			}
		}
		sql := "UPDATE topo_nodes SET lag_id=NULL WHERE device_id=" + i64(device) + " AND type='port' AND lag_id IS NOT NULL"
		if len(members) > 0 {
			ids := make([]string, len(members))
			for i, m := range members {
				ids[i] = i64(m)
			}
			sql += " AND id NOT IN (" + joinStrings(ids, ",") + ")"
		}
		r.exec(sql)
		r.Data.RefreshDeviceLags(device)
	}
	if len(snaps[TypeLearnedMacs]) > 0 {
		type entry struct {
			macs  map[string]bool
			count *int64
		}
		perPort := map[int64]*entry{}
		var order []int64
		for _, s := range snaps[TypeLearnedMacs] {
			for _, row := range s.Rows {
				ix := Int(row["if_index"])
				e := perPort[ix]
				if e == nil {
					e = &entry{macs: map[string]bool{}}
					perPort[ix] = e
					order = append(order, ix)
				}
				if !emptyStr(row["mac"]) {
					e.macs[normalize.ASCIILower(Str(row["mac"]))] = true
				} else if normalize.Isset(row, "port_mac_count") {
					c := int64(0)
					if e.count != nil {
						c = *e.count
					}
					v := max64(c, Int(row["port_mac_count"]))
					e.count = &v
				}
			}
		}
		for _, ix := range order {
			r.Port(device, ix, Map{"if_index": ix, "pseudo": false}, nil)
		}
		for _, p := range r.query("SELECT id,attrs FROM topo_nodes WHERE device_id="+i64(device)+" AND type='port' ORDER BY id", 2) {
			before := DecodeMap(p[1].S)
			attrs := copyMap(before)
			ix := int64(-1)
			if normalize.Isset(before, "if_index") {
				ix = Int(before["if_index"])
			}
			e := perPort[ix]
			delete(attrs, "learned_mac_count")
			switch {
			case e == nil:
				attrs["learned_macs"] = []any{}
			case len(e.macs) > 0:
				macs := make([]string, 0, len(e.macs))
				for m := range e.macs {
					macs = append(macs, m)
				}
				sort.Strings(macs)
				l := make([]any, len(macs))
				for i, m := range macs {
					l[i] = m
				}
				attrs["learned_macs"] = l
			default:
				attrs["learned_macs"] = []any{}
				if e.count != nil {
					attrs["learned_mac_count"] = *e.count
				} else {
					attrs["learned_mac_count"] = nil
				}
			}
			r.WriteAttrs(p[0].Int(), attrs, before)
		}
	}
	return StepResult{OK: true}
}

// NoteFailedReporter: a reporter with a failed step is failed for the rest of the run (§6.8).
func (r *Run) NoteFailedReporter(hostid int64, rp *Reporter, step, errText string) {
	r.FailedHosts[hostid] = true
	for _, s := range rp.Snapshots[TypeNeighbors] {
		r.FrozenItemids[s.ItemID] = true
	}
	f := r.Summary.Get("reporters_failed").(*OMap)
	f.Set("count", Int(f.Get("count"))+1)
	list := f.Get("list").([]any)
	if len(list) < 200 {
		if len(errText) > 300 {
			errText = errText[:300]
		}
		o := NewOMap()
		o.Set("hostid", hostid)
		o.Set("host", rp.Host)
		o.Set("step", step)
		o.Set("error", errText)
		f.Set("list", append(list, o))
	}
}

// FollowNames: a port follows its name (§6.6, 2.65).
func (r *Run) FollowNames(device int64, snaps []*Snapshot) {
	rowName := map[int64]string{}
	var idxOrder []int64
	for _, s := range snaps {
		for _, row := range s.Rows {
			ix := Int(row["if_index"])
			name := Str(row["name"])
			if emptyStr(row["name"]) {
				name = Str(row["descr"])
			}
			if old, ok := rowName[ix]; !ok || old == "" {
				if !ok {
					idxOrder = append(idxOrder, ix)
				}
				rowName[ix] = name
			}
		}
	}
	if len(rowName) == 0 {
		return
	}
	rowsWithName := map[string][]int64{}
	var nameOrder []string
	for _, ix := range idxOrder {
		if n := rowName[ix]; n != "" {
			if _, ok := rowsWithName[n]; !ok {
				nameOrder = append(nameOrder, n)
			}
			rowsWithName[n] = append(rowsWithName[n], ix)
		}
	}
	ids := r.Data.PortIDs(device)
	ports := map[int64]Map{}
	for _, id := range ids {
		ports[id] = r.NodeAttrs(id)
	}
	realByName := map[string][]int64{}
	indexHolder := map[int64][]int64{}
	for _, id := range ids {
		a := ports[id]
		if normalize.Isset(a, "if_index") {
			indexHolder[Int(a["if_index"])] = append(indexHolder[Int(a["if_index"])], id)
		}
		if phpEmpty(a["pseudo"]) && !emptyStr(a["name"]) {
			realByName[Str(a["name"])] = append(realByName[Str(a["name"])], id)
		}
	}
	moves := map[int64]int64{}
	var moveOrder []int64
	for _, name := range nameOrder {
		indexes := rowsWithName[name]
		if len(indexes) != 1 || len(realByName[name]) != 1 {
			continue
		}
		id, ix := realByName[name][0], indexes[0]
		if normalize.Isset(ports[id], "if_index") && Int(ports[id]["if_index"]) == ix {
			continue
		}
		pseudoHolds := false
		for _, h := range indexHolder[ix] {
			if !phpEmpty(ports[h]["pseudo"]) {
				pseudoHolds = true
			}
		}
		if pseudoHolds {
			continue
		}
		if _, ok := moves[id]; !ok {
			moveOrder = append(moveOrder, id)
		}
		moves[id] = ix
	}
	if len(moves) == 0 {
		return
	}
	taken := map[int64]bool{}
	for _, ix := range moves {
		taken[ix] = true
	}
	for _, id := range moveOrder {
		attrs := copyMap(ports[id])
		attrs["if_index"] = moves[id]
		r.WriteAttrs(id, attrs, ports[id])
		r.incSummary("ports_index_followed")
	}
	for _, id := range ids {
		a := ports[id]
		if _, moved := moves[id]; moved || !normalize.Isset(a, "if_index") || !taken[Int(a["if_index"])] || !phpEmpty(a["pseudo"]) {
			continue
		}
		attrs := copyMap(a)
		delete(attrs, "if_index")
		r.WriteAttrs(id, attrs, a)
		r.incSummary("ports_index_dropped")
	}
}

// PortSnapshots: the PORTS snapshots of one host as one list; unchanged when two disagree (§6.6, 2.93).
func PortSnapshots(snaps []*Snapshot) ([]*Snapshot, bool) {
	if len(snaps) < 2 {
		return snaps, false
	}
	type maps struct {
		byName  map[string]int64
		byIndex map[int64]string
	}
	ms := make([]maps, len(snaps))
	for k, s := range snaps {
		ms[k] = maps{map[string]int64{}, map[int64]string{}}
		for _, row := range s.Rows {
			name := Str(row["name"])
			if emptyStr(row["name"]) {
				name = Str(row["descr"])
			}
			if name != "" {
				ms[k].byName[name] = Int(row["if_index"])
			}
			ms[k].byIndex[Int(row["if_index"])] = name
		}
	}
	agree := true
	for a := range snaps {
		for b := range snaps {
			if a >= b {
				continue
			}
			for name, ix := range ms[a].byName {
				if v, ok := ms[b].byName[name]; ok && v != ix {
					agree = false
				}
			}
			for ix, name := range ms[a].byIndex {
				if v, ok := ms[b].byIndex[ix]; ok && name != "" && v != "" && v != name {
					agree = false
				}
			}
		}
	}
	return snaps, !agree
}
