/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

// The port of IngestKeys.php: identity keys and segments (model §6.7.0).

import (
	"regexp"
	"strings"

	"golang.zabbix.com/agent2/pkg/topology/normalize"
)

// ChassisKeyTypes: the chassis id subtypes that give a chassis key.
var ChassisKeyTypes = []string{"macAddress", "networkAddress", "local", "chassisComponent"}

// SegmentOf: the segment of a host: pg:<id>, proxy:<id> or server; read once per host per run.
func (r *Run) SegmentOf(hostid int64) string {
	if s, ok := r.RunSegments[hostid]; ok {
		return s
	}
	segment := "server"
	rows, err := r.DB.Query("SELECT monitored_by,proxyid,proxy_groupid FROM hosts WHERE hostid="+i64(hostid), 3)
	if err == nil && len(rows) > 0 {
		row := rows[0]
		if row[0].Int() == 2 && row[2].Valid {
			segment = "pg:" + row[2].S
		} else if row[0].Int() == 1 && row[1].Valid {
			segment = "proxy:" + row[1].S
		}
	}
	r.RunSegments[hostid] = segment
	return segment
}

func inStr(v string, list []string) bool {
	for _, x := range list {
		if x == v {
			return true
		}
	}
	return false
}

// ChassisKey: the one rule of the chassis key (model §6.7.0, 2.59, 2.62, 2.112). typ nil = no subtype name.
func ChassisKey(value *string, typ *string, segment string) *string {
	if value == nil || *value == "" {
		return nil
	}
	if (typ == nil || *typ == "" || *typ == "macAddress") && normalize.MacLike(*value) {
		if normalize.IsPlaceholderMac(value) {
			return nil
		}
		k := "chassis:mac:" + normalize.ASCIILower(*value)
		return &k
	}
	if typ == nil || !inStr(*typ, ChassisKeyTypes) {
		return nil
	}
	if *typ == "macAddress" {
		if o := normalize.MacOctets(*value); o != nil && len(o) != 6 {
			return nil
		}
	}
	k := cut300("chassis:" + *typ + ":" + segment + ":" + *value)
	return &k
}

func cut300(s string) string {
	if len(s) > 300 {
		return s[:300]
	}
	return s
}

// IPKey: ip:<segment>:<addr>, nil for no address.
func IPKey(addr *string, segment string) *string {
	if addr == nil || *addr == "" {
		return nil
	}
	k := cut300("ip:" + segment + ":" + *addr)
	return &k
}

// KeyHolders: the Devices that hold a key, by id.
func (r *Run) KeyHolders(key string, replaced bool) []int64 { return r.Data.KeyHolders(key, replaced) }

// ClassHolders: the Devices that a key finds with the merge records of §6.7.8.
func (r *Run) ClassHolders(key string, replaced bool) []int64 {
	own := r.KeyHolders(key, replaced)
	var aliases []string
	if !replaced {
		aliases = r.AliasKeys(key)
	}
	if len(aliases) == 0 {
		return own
	}
	seen := map[int64]bool{}
	var all []int64
	add := func(id int64) {
		if !seen[id] {
			seen[id] = true
			all = append(all, id)
		}
	}
	for _, id := range own {
		add(id)
	}
	for _, other := range aliases {
		for _, id := range r.KeyHolders(other, false) {
			add(id)
		}
	}
	if len(all) <= 1 || len(own) > 1 {
		if len(own) > 1 {
			return own
		}
		return all
	}
	r.NoteAmbiguous(key, all)
	return own
}

// InsertKey writes a key row.
func (r *Run) InsertKey(device int64, key, kind string, seenAt int64, replaced bool) {
	rep := "0"
	if replaced {
		rep = "1"
	}
	r.exec("INSERT INTO topo_identity_keys (device_id," + r.QKey + ",kind,first_seen,replaced) VALUES (" + i64(device) + "," + r.DB.Quote(key) + "," + r.DB.Quote(kind) + "," + i64(seenAt) + "," + rep + ")")
	r.Data.NoteKeyInserted(device, key, kind, replaced)
}

// RegisterKeys: the keys that a row or a reporter gives to the Device it found or made.
func (r *Run) RegisterKeys(device int64, incoming Map, seenAt int64, byReporter bool) {
	if !byReporter && r.Data.IsReporterSelf(device) {
		return
	}
	if ck, ok := incoming["cdp_key"].(string); ok && incoming["cdp_key"] != nil {
		if len(r.KeyHolders(ck, false)) == 0 {
			r.InsertKey(device, ck, "cdp", seenAt, false)
		}
	}
	key, ok := incoming["chassis_key"].(string)
	if !ok || r.Data.DeviceHoldsKey(device, key) || r.Data.DeviceHasKind(device, "chassis") {
		return
	}
	if !byReporter {
		for _, h := range r.KeyHolders(key, false) {
			if h != device {
				return
			}
		}
	}
	r.InsertKey(device, key, "chassis", seenAt, false)
}

// SkipReason: why the upgrade of old data built no key for a value.
func SkipReason(key, segment *string) *string {
	if key == nil {
		s := "not_hardware_id"
		return &s
	}
	if segment == nil && !strings.HasPrefix(*key, "chassis:mac:") {
		s := "no_segment"
		return &s
	}
	return nil
}

var reSysnameKey = regexp.MustCompile(`^sysname:(\d+):`)

// BuildIdentityKeys: the identity keys of the stored Devices at the start of a run (§6.7.0): orphans, the upgrade to 2.47, the chassis keys of Devices without any.
func (r *Run) BuildIdentityKeys() {
	n := r.query("SELECT COUNT(*) FROM topo_identity_keys WHERE device_id NOT IN (SELECT id FROM topo_nodes WHERE type='device')", 1)
	r.Summary.Set("identity_keys_orphaned", n[0][0].Int())
	r.exec("DELETE FROM topo_identity_keys WHERE device_id NOT IN (SELECT id FROM topo_nodes WHERE type='device')")
	r.Data.Invalidate()

	for _, row := range r.query("SELECT id,attrs FROM topo_nodes WHERE type='device' AND (JSON_EXTRACT(attrs,'$.scope_port') IS NOT NULL)", 2) {
		attrs := DecodeMap(row[1].S)
		if !normalize.Isset(attrs, "scope_port") {
			continue
		}
		attrs["scope_ports"] = int64sToAny(normalize.ScopePorts(attrs))
		delete(attrs, "scope_port")
		r.exec("UPDATE topo_nodes SET attrs=" + r.DB.Quote(Encode(attrs)) + ",updated_at=" + i64(r.Now) + " WHERE id=" + row[0].S)
	}
	sysnameKeys := map[int64]int64{}
	for _, row := range r.query("SELECT device_id,"+r.QKey+" AS k FROM topo_identity_keys WHERE kind='sysname' AND replaced=0 ORDER BY device_id,first_seen DESC,"+r.QKey, 2) {
		if m := reSysnameKey.FindStringSubmatch(row[1].S); m != nil {
			if _, ok := sysnameKeys[row[0].Int()]; !ok {
				sysnameKeys[row[0].Int()] = normalize.PHPStringToInt(m[1])
			}
		}
	}
	for _, dev := range r.query("SELECT d.id,d.attrs FROM topo_nodes d WHERE d.type='device' AND d.represented_by_node_id IS NULL AND NOT EXISTS (SELECT 1 FROM topo_identity_keys k WHERE k.device_id=d.id AND k.kind IN ('chassis','cdp'))", 2) {
		attrs := DecodeMap(dev[1].S)
		if !emptyStr(attrs["chassis_id"]) || len(normalize.ScopePorts(attrs)) > 0 {
			continue
		}
		var port *int64
		if p, ok := sysnameKeys[dev[0].Int()]; ok {
			port = &p
		} else {
			f := r.query("SELECT local_port_id FROM topo_observations WHERE device_id="+dev[0].S+" AND local_port_id IS NOT NULL AND outcome<>'old_snapshot' ORDER BY last_seen DESC,id DESC LIMIT 1", 1)
			if len(f) > 0 {
				p := f[0][0].Int()
				port = &p
			}
		}
		if port != nil {
			attrs["scope_ports"] = []any{*port}
			r.exec("UPDATE topo_nodes SET attrs=" + r.DB.Quote(Encode(attrs)) + ",updated_at=" + i64(r.Now) + " WHERE id=" + dev[0].S)
		}
	}
	r.exec("DELETE FROM topo_identity_keys WHERE kind IN ('ip','sysname')")
	r.Data.Invalidate()

	built := r.Summary.Get("identity_keys_built").(*OMap)
	for _, dev := range r.query("SELECT d.id,d.attrs,d.represented_by_matched_by AS matched_by,h.host_ref FROM topo_nodes d LEFT JOIN topo_nodes h ON h.id=d.represented_by_node_id AND h.type='host'"+
		" WHERE d.type='device' AND NOT EXISTS (SELECT 1 FROM topo_identity_keys k WHERE k.device_id=d.id) ORDER BY d.id", 4) {
		attrs := DecodeMap(dev[1].S)
		type want struct {
			value    string
			replaced bool
		}
		var wanted []want
		if !emptyStr(attrs["chassis_id"]) {
			wanted = append(wanted, want{Str(attrs["chassis_id"]), false})
		}
		if list, ok := attrs["replaced_chassis"].([]any); ok {
			for _, old := range list {
				wanted = append(wanted, want{Str(old), true})
			}
		} else if m, ok := attrs["replaced_chassis"].(map[string]any); ok {
			for _, k := range sortedKeys(m) {
				wanted = append(wanted, want{Str(m[k]), true})
			}
		}
		if len(wanted) == 0 {
			continue
		}
		var segment *string
		if dev[2].Valid && dev[2].S == "reporter_self" && dev[3].Valid {
			s := r.SegmentOf(normalize.PHPStringToInt(dev[3].S))
			segment = &s
		} else {
			f := r.query("SELECT i.hostid FROM topo_observations o JOIN items i ON i.itemid=o.itemid WHERE o.device_id="+dev[0].S+" AND o.outcome<>'old_snapshot' ORDER BY o.last_seen DESC,o.id DESC LIMIT 1", 1)
			if len(f) > 0 {
				s := r.SegmentOf(f[0][0].Int())
				segment = &s
			}
		}
		nbuilt := int64(0)
		var skipped *string
		for _, w := range wanted {
			seg := ""
			if segment != nil {
				seg = *segment
			}
			v := w.value
			key := ChassisKey(&v, nil, seg)
			if reason := SkipReason(key, segment); reason != nil {
				if skipped == nil {
					skipped = reason
				}
				continue
			}
			if len(r.query("SELECT 1 FROM topo_identity_keys WHERE device_id="+dev[0].S+" AND "+r.QKey+"="+r.DB.Quote(*key), 1)) == 0 {
				seen := r.Now
				if normalize.Isset(attrs, "last_seen") {
					seen = Int(attrs["last_seen"])
				}
				r.InsertKey(dev[0].Int(), *key, "chassis", seen, w.replaced)
				nbuilt++
			}
		}
		built.Set("devices", Int(built.Get("devices"))+1)
		built.Set("keys", Int(built.Get("keys"))+nbuilt)
		if skipped != nil {
			list := built.Get("skipped").([]any)
			if len(list) < 200 {
				o := NewOMap()
				o.Set("device_id", dev[0].Int())
				o.Set("reason", *skipped)
				built.Set("skipped", append(list, o))
			}
		}
	}
}

func int64sToAny(a []int64) []any {
	out := make([]any, len(a))
	for i, v := range a {
		out[i] = v
	}
	return out
}

func sortedKeys(m map[string]any) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sortStrings(keys)
	return keys
}

func sortStrings(a []string) {
	for i := 1; i < len(a); i++ {
		for j := i; j > 0 && a[j-1] > a[j]; j-- {
			a[j-1], a[j] = a[j], a[j-1]
		}
	}
}
