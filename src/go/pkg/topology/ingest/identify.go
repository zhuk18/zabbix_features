/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

// The port of IngestIdentify.php: the step "Identify the far Device" (model §6.0, §6.7.1, §6.7.4).

import (
	"sort"
	"strconv"

	"golang.zabbix.com/agent2/pkg/topology/normalize"
)

// Lookup is the chassis of an identity: [key, raw value, kind] (kind "" = chassis_id).
type Lookup struct {
	Key, Raw, Kind string
}

// Resolution is what resolveDevice found: a Device (ID, Kind) or a shared key (Shared, IDs).
type Resolution struct {
	Shared bool
	ID     int64
	Kind   string
	Raw    string
	IDs    []int64
	Value  string
}

// ResolveDevice is IngestIdentify::resolveDevice; nil when nothing is found.
func (r *Run) ResolveDevice(lookup *Lookup, forReporter bool, exclude []int64) *Resolution {
	if lookup == nil || lookup.Key == "" {
		return nil
	}
	kind := lookup.Kind
	if kind == "" {
		kind = "chassis_id"
	}
	ids := r.ClassHolders(lookup.Key, false)
	if forReporter || len(exclude) > 0 {
		var kept []int64
		for _, id := range ids {
			if containsID(exclude, id) {
				continue
			}
			if forReporter {
				rows := r.query("SELECT represented_by_node_id FROM topo_nodes WHERE id="+i64(id), 1)
				if len(rows) == 0 || rows[0][0].Valid {
					continue
				}
			}
			kept = append(kept, id)
		}
		ids = kept
	}
	if len(ids) > 1 {
		return &Resolution{Shared: true, Kind: kind, Raw: lookup.Raw, IDs: ids, Value: lookup.Key}
	}
	if len(ids) == 1 {
		return &Resolution{ID: ids[0], Kind: kind}
	}
	if rep := r.KeyHolders(lookup.Key, true); len(rep) == 1 {
		return &Resolution{ID: rep[0], Kind: "replaced_chassis"}
	}
	return nil
}

func containsID(list []int64, id int64) bool {
	for _, x := range list {
		if x == id {
			return true
		}
	}
	return false
}

// NoteShared: an identifier found on several Devices (once per key and value).
func (r *Run) NoteShared(kind, value string, ids []int64) {
	shared := r.Summary.Get("identity_keys_shared").(*OMap)
	list, _ := shared.Get("list").([]any)
	for _, e := range list {
		m := e.(*OMap)
		if m.Get("key") == kind && m.Get("value") == value {
			return
		}
	}
	shared.Set("count", Int(shared.Get("count"))+1)
	if len(list) < 200 {
		o := NewOMap()
		o.Set("key", kind)
		o.Set("value", value)
		o.Set("node_ids", int64sToAny(ids))
		shared.Set("list", append(list, o))
	}
}

// Device is IngestIdentify::device: the Device of an incoming identity (found, refreshed or made). nil: a shared key
// (nothing changed); 0: no_create (a limited port).
func (r *Run) Device(in Map, localPortID *int64, seenAt int64, forReporter bool, exclude []int64, forceNew bool) *int64 {
	var match *Resolution
	if normalize.Isset(in, "found_device_id") {
		match = &Resolution{ID: Int(in["found_device_id"]), Kind: "match"}
	} else {
		var lookup *Lookup
		if normalize.Isset(in, "chassis_key") {
			raw := Str(in["chassis_key"])
			if normalize.Isset(in, "chassis_raw") {
				raw = Str(in["chassis_raw"])
			}
			lookup = &Lookup{Key: Str(in["chassis_key"]), Raw: raw}
		} else if normalize.Isset(in, "own_cdp_key") {
			raw := Str(in["own_cdp_key"])
			if normalize.Isset(in, "own_cdp_raw") {
				raw = Str(in["own_cdp_raw"])
			}
			lookup = &Lookup{Key: Str(in["own_cdp_key"]), Raw: raw, Kind: "cdp_key"}
		}
		if !forceNew {
			match = r.ResolveDevice(lookup, forReporter, exclude)
		}
	}
	if match != nil && match.Shared {
		r.NoteShared(match.Kind, match.Raw, match.IDs)
		if !forReporter {
			r.NoteKeyShared(match.IDs, match.Value, match.Raw)
		}
		return nil
	}
	if match != nil {
		id := match.ID
		owner, ownerBy := r.Data.OwnerOf(id)
		hasReporter := ownerBy != nil && *ownerBy == "reporter_self" && owner != nil
		before := r.NodeAttrs(id)
		attrs := copyMap(before)
		rowSource := "lldp"
		if normalize.Isset(in, "source") {
			rowSource = Str(in["source"])
		}
		valueSource := Map{}
		if vs, ok := before["value_source"].(map[string]any); ok {
			valueSource = copyMap(vs)
		}
		for _, key := range []string{"mac", "chassis_id", "chassis_text", "mgmt_ip", "sysname", "vendor"} {
			v, ok := in[key]
			if !ok || v == nil || v == "" {
				continue
			}
			storedEmpty := emptyStr(before[key]) || (key == "vendor" && before[key] == "unknown")
			if hasReporter && !storedEmpty {
				continue
			}
			if !hasReporter && !storedEmpty && rowSource != "lldp" && !normalize.Isset(valueSource, key) {
				continue
			}
			if (key == "chassis_id" || key == "mac") && !emptyStr(before["chassis_id"]) && !Same(in["chassis_id"], before["chassis_id"]) {
				continue
			}
			attrs[key] = v
			if rowSource != "lldp" && !hasReporter && !(key == "vendor" && v == "unknown") {
				valueSource[key] = rowSource
			} else {
				delete(valueSource, key)
			}
		}
		if len(valueSource) > 0 {
			attrs["value_source"] = valueSource
		} else {
			delete(attrs, "value_source")
		}
		if r.WriteAttrs(id, attrs, before) {
			r.incSummary("devices_updated")
		}
		r.RegisterKeys(id, in, seenAt, false)
		r.GiveKeys(id, seenAt)
		return &id
	}
	sysname := any("")
	if normalize.Isset(in, "sysname") {
		sysname = in["sysname"]
	}
	vendor := any("unknown")
	if normalize.Isset(in, "vendor") {
		vendor = in["vendor"]
	}
	attrs := Map{"mac": in["mac"], "chassis_id": in["chassis_id"], "mgmt_ip": in["mgmt_ip"], "sysname": sysname, "vendor": vendor, "last_seen": seenAt}
	if in["chassis_text"] != nil {
		attrs["chassis_text"] = in["chassis_text"]
	}
	if normalize.Isset(in, "scope_port") {
		attrs["scope_ports"] = []any{Int(in["scope_port"])}
	}
	if normalize.Isset(in, "source") && Str(in["source"]) != "lldp" {
		vs := Map{}
		for _, key := range []string{"mac", "chassis_id", "mgmt_ip", "sysname"} {
			if !emptyStr(attrs[key]) {
				vs[key] = in["source"]
			}
		}
		if len(vs) > 0 {
			attrs["value_source"] = vs
		}
	}
	if b, _ := in["no_create"].(bool); b {
		zero := int64(0)
		return &zero
	}
	js := Encode(attrs)
	r.exec("INSERT INTO topo_nodes (type,attrs,created_at,updated_at) VALUES ('device'," + r.DB.Quote(js) + "," + i64(r.Now) + "," + i64(r.Now) + ")")
	r.incSummary("devices_created")
	id := r.lastInsertID()
	r.Data.NoteNodeInserted(id, "device", nil, js)
	switch {
	case normalize.Isset(in, "chassis_key"):
		r.InsertKey(id, Str(in["chassis_key"]), "chassis", seenAt, false)
	case normalize.Isset(in, "cdp_key"):
		r.InsertKey(id, Str(in["cdp_key"]), "cdp", seenAt, false)
	case normalize.Isset(in, "own_cdp_key"):
		r.InsertKey(id, Str(in["own_cdp_key"]), "cdp", seenAt, false)
	}
	r.GiveKeys(id, seenAt)
	return &id
}

// NoteDuplicate: a duplicate candidate shown on a Device.
func (r *Run) NoteDuplicate(on int64, other *int64, reason, key, value string) {
	o := int64(0)
	var dev any
	if other != nil {
		o = *other
		dev = *other
	}
	if r.DuplicateCandidates[on] == nil {
		r.DuplicateCandidates[on] = map[string]Map{}
	}
	r.DuplicateCandidates[on][reason+"|"+strconv.FormatInt(o, 10)+"|"+key+"|"+value] = Map{"device_id": dev, "reason": reason, "key": key, "value": value}
}

// NoteKeyShared: `key_shared` on each of the Devices for each other one.
func (r *Run) NoteKeyShared(ids []int64, key, value string) {
	for _, one := range ids {
		for _, other := range ids {
			if one != other {
				o := other
				r.NoteDuplicate(one, &o, "key_shared", key, value)
			}
		}
	}
}

// NoteChassisChange: a reporter reports another chassis than its Device has.
func (r *Run) NoteChassisChange(device int64, chassis, key string) {
	r.ChassisChanges[device] = [2]string{chassis, key}
}

// LoadPortScope: the Devices without a chassis and without an association, by their scope ports, with their addresses and name.
func (r *Run) LoadPortScope() {
	if r.PortScope != nil {
		return
	}
	r.PortScope = map[int64]map[int64]*ScopeDevice{}
	known := map[int64][]int64{}
	for _, row := range r.query("SELECT d.id,d.attrs FROM topo_nodes d WHERE d.type='device' AND d.represented_by_node_id IS NULL AND NOT EXISTS (SELECT 1 FROM topo_identity_keys k WHERE k.device_id=d.id AND k.kind='chassis')", 2) {
		attrs := DecodeMap(row[1].S)
		ports := normalize.ScopePorts(attrs)
		if !emptyStr(attrs["chassis_id"]) || len(ports) == 0 {
			continue
		}
		addrs := map[string]bool{}
		if s, ok := attrs["mgmt_ip"].(string); ok {
			if t := normalize.IPText(s); t != nil && normalize.CountsAsIdentity(*t) {
				addrs[*t] = true
			}
		}
		id := row[0].Int()
		for _, p := range ports {
			if r.PortScope[p] == nil {
				r.PortScope[p] = map[int64]*ScopeDevice{}
			}
			a := map[string]bool{}
			for k := range addrs {
				a[k] = true
			}
			r.PortScope[p][id] = &ScopeDevice{Addrs: a, Name: Str(attrs["sysname"])}
		}
		known[id] = ports
	}
	if len(known) == 0 {
		return
	}
	for _, row := range r.query("SELECT o.device_id,o.remote_attrs FROM topo_observations o JOIN topo_nodes d ON d.id=o.device_id AND d.type='device' AND d.represented_by_node_id IS NULL"+
		" WHERE o.outcome<>'old_snapshot' AND NOT EXISTS (SELECT 1 FROM topo_identity_keys k WHERE k.device_id=d.id AND k.kind='chassis')", 2) {
		dev := row[0].Int()
		ports, ok := known[dev]
		if !ok {
			continue
		}
		for _, a := range normalize.ClaimAddresses(DecodeMap(row[1].S)) {
			for _, p := range ports {
				r.PortScope[p][dev].Addrs[a] = true
			}
		}
	}
}

// RegisterPortDevice: a Device without a chassis of a port, with its addresses and name (kept up to date by the claims of the run).
func (r *Run) RegisterPortDevice(localPort, device int64, addrs []string, name string) {
	r.LoadPortScope()
	if r.PortScope[localPort] == nil {
		r.PortScope[localPort] = map[int64]*ScopeDevice{}
	}
	e := r.PortScope[localPort][device]
	if e == nil {
		e = &ScopeDevice{Addrs: map[string]bool{}}
		r.PortScope[localPort][device] = e
	}
	for _, a := range addrs {
		e.Addrs[a] = true
	}
	if name != "" {
		e.Name = name
	}
}

// Chassisless is the answer of findChassisless: found (ID, ByClass), ambiguous, new, new_key or skip.
type Chassisless struct {
	Kind    string
	ID      int64
	ByClass bool
}

// ClaimOnPort is a claim with a chassis on a port (port_chassis_claims): its Device, addresses, name and chassis.
func claimSide(m Map) normalize.ClaimSide {
	var addrs []string
	if l, ok := m["addrs"].([]string); ok {
		addrs = l
	} else if l, ok := m["addrs"].([]any); ok {
		for _, a := range l {
			addrs = append(addrs, Str(a))
		}
	}
	return normalize.ClaimSide{Addrs: addrs, Name: Str(m["name"]), Chassis: Str(m["chassis"])}
}

// FindChassisless: the Device of a claim without a chassis, by the rows of §6.7.1 in order.
func (r *Run) FindChassisless(hostid int64, segment string, localPort int64, claim Map, joinsOnly bool) Chassisless {
	cs := claimSide(claim)
	reporters := map[int64]bool{}
	for _, a := range cs.Addrs {
		hosts := r.ReporterByAddress[segment][a]
		if len(hosts) == 1 {
			for h := range hosts {
				if h != hostid && normalize.ClaimsMatch(cs, normalize.ClaimSide{Addrs: []string{a}}) {
					reporters[h] = true
				}
			}
		}
	}
	if len(reporters) == 1 {
		for h := range reporters {
			if dev, ok := r.ReporterDeviceOf[h]; ok {
				return Chassisless{Kind: "found", ID: dev}
			}
		}
	}
	matching := map[int64]bool{}
	for _, on := range r.PortChassisClaims[strconv.FormatInt(hostid, 10)+"|"+strconv.FormatInt(localPort, 10)] {
		if on["device_id"] != nil && normalize.ClaimsMatch(cs, claimSide(on)) {
			matching[Int(on["device_id"])] = true
		}
	}
	if len(matching) == 1 {
		for id := range matching {
			return Chassisless{Kind: "found", ID: id}
		}
	}
	if joinsOnly {
		return Chassisless{Kind: "skip"}
	}
	if normalize.Isset(claim, "cdp_key") {
		ck := Str(claim["cdp_key"])
		holders := r.ClassHolders(ck, false)
		if len(holders) > 1 {
			r.NoteKeyShared(holders, ck, Str(claim["name"]))
		}
		switch {
		case len(holders) == 1:
			return Chassisless{Kind: "found", ID: holders[0]}
		case len(holders) > 1:
			return Chassisless{Kind: "ambiguous"}
		}
		return Chassisless{Kind: "new_key"}
	}
	r.LoadPortScope()
	var found []int64
	for id, dev := range r.PortScope[localPort] {
		addrs := make([]string, 0, len(dev.Addrs))
		for a := range dev.Addrs {
			addrs = append(addrs, a)
		}
		if normalize.ClaimsMatch(cs, normalize.ClaimSide{Addrs: addrs, Name: dev.Name}) {
			found = append(found, id)
		}
	}
	sort.Slice(found, func(i, j int) bool { return found[i] < found[j] })
	byClass := false
	if r.HasPortClasses() {
		if ownKey := r.OwnPortKey(hostid, localPort, Str(claim["name"])); ownKey != nil {
			classFound := r.PortClassDevices(*ownKey)
			if len(classFound) > 0 {
				for _, id := range classFound {
					if !containsID(found, id) {
						byClass = true
						found = append(found, id)
					}
				}
				if len(found) > 1 {
					r.NoteAmbiguous(*ownKey, found)
				}
			}
		}
	}
	switch {
	case len(found) == 1:
		return Chassisless{Kind: "found", ID: found[0], ByClass: byClass}
	case len(found) > 1:
		return Chassisless{Kind: "ambiguous"}
	}
	return Chassisless{Kind: "new"}
}
