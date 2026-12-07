/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

// The port of IngestDecisions.php: the operator's decisions as records (model §6.7.8, 2.106; task 129).

import (
	"fmt"
	"regexp"
	"sort"
	"strconv"
	"strings"

	"golang.zabbix.com/agent2/pkg/topology/normalize"
)

// Decisions is the state of IngestDecisions.
type Decisions struct {
	records       []*Record
	classes       *MergeClasses
	alias         map[string][]string
	primary       map[string]string
	portKeyed     map[string][]int64
	portKeyedOK   bool
	portClass     map[string][]string
	keptNames     map[int64]string
	reporterPorts map[int64]map[int64]string // hostid => port id => name key
	reporterOK    bool
}

var reMacAnyCase = regexp.MustCompile(`(?i)^([0-9a-f]{2}:){5}[0-9a-f]{2}$`)

func listOfStrings(v any) []string {
	var out []string
	switch t := v.(type) {
	case []any:
		for _, x := range t {
			out = append(out, Str(x))
		}
	case map[string]any:
		for _, k := range sortedKeysOf(t) {
			out = append(out, Str(t[k]))
		}
	case nil:
	default:
		out = append(out, Str(t))
	}
	return out
}

func diffStrings(a []string, minus ...[]string) []string {
	drop := map[string]bool{}
	for _, l := range minus {
		for _, x := range l {
			drop[x] = true
		}
	}
	var out []string
	for _, x := range a {
		if !drop[x] {
			out = append(out, x)
		}
	}
	return out
}

func uniqueStrings(a []string) []string {
	seen := map[string]bool{}
	var out []string
	for _, x := range a {
		if !seen[x] {
			seen[x] = true
			out = append(out, x)
		}
	}
	return out
}

func strsToAny(a []string) []any {
	out := make([]any, len(a))
	for i, s := range a {
		out[i] = s
	}
	return out
}

// LoadDecisions reads the records and builds the merge classes (stage Normalize).
func (r *Run) LoadDecisions() {
	d := &Decisions{alias: map[string][]string{}, primary: map[string]string{}, portClass: map[string][]string{}, keptNames: map[int64]string{}}
	r.dec = d
	counts := om("merge", int64(0), "not_same", int64(0), "accept_chassis", int64(0), "associate", int64(0))
	r.Summary.Set("decisions", counts)
	r.Summary.Set("decisions_conflict", []any{})
	r.Summary.Set("decisions_ambiguous", []any{})
	r.Summary.Set("decisions_not_applied", []any{})
	rows, err := r.DB.Query("SELECT decisionid,kind,key_a,key_b,hostid,proxyid,keys_b FROM topo_decision ORDER BY decisionid", 7)
	if err == nil {
		for _, row := range rows {
			d.records = append(d.records, &Record{DecisionID: row[0].Int(), Kind: row[1].S, KeyA: row[2].S, KeyB: optStr(row[3]), HostID: optInt(row[4]), ProxyID: optInt(row[5]), KeysB: optStr(row[6])})
		}
	}
	for _, rec := range d.records {
		counts.Set(rec.Kind, Int(counts.Get(rec.Kind))+1)
	}
	d.classes = ComputeMergeClasses(d.records)
	conf := []any{}
	for _, c := range d.classes.Conflicts {
		conf = append(conf, om("merge", c[0], "not_same", c[1]))
	}
	r.Summary.Set("decisions_conflict", conf)
	firstA := map[int]string{}
	for _, rec := range d.records {
		if rec.Kind == KindMerge {
			if c, ok := d.classes.ClassOf[rec.KeyA]; ok {
				if _, set := firstA[c]; !set {
					firstA[c] = rec.KeyA
				}
			}
		}
	}
	classIDs := make([]int, 0, len(d.classes.Keys))
	for c := range d.classes.Keys {
		classIDs = append(classIDs, c)
	}
	sort.Ints(classIDs)
	for _, c := range classIDs {
		keys := d.classes.Keys[c]
		for _, k := range keys {
			if a, ok := firstA[c]; ok {
				d.primary[k] = a
			}
		}
		var named, ports []string
		for _, k := range keys {
			if IsPortKey(k) {
				ports = append(ports, k)
			} else {
				named = append(named, k)
			}
		}
		if len(named) >= 2 {
			for _, k := range named {
				d.alias[k] = diffStrings(named, []string{k})
			}
		}
		if len(ports) > 1 {
			for _, k := range ports {
				d.portClass[k] = diffStrings(ports, []string{k})
			}
		}
	}
	r.ReleaseKeys()
}

// HasPortClasses: a `port:` merge exists.
func (r *Run) HasPortClasses() bool { return r.dec != nil && len(r.dec.portClass) > 0 }

func (r *Run) loadReporterPorts() {
	d := r.dec
	if d.reporterOK {
		return
	}
	d.reporterOK = true
	d.reporterPorts = map[int64]map[int64]string{}
	for _, row := range r.query("SELECT p.id,p.attrs,h.host_ref FROM topo_nodes p JOIN topo_nodes d ON d.id=p.device_id JOIN topo_nodes h ON h.id=d.represented_by_node_id AND h.type='host' WHERE p.type='port'", 3) {
		key := normalize.AddressNameKey(Str(DecodeMap(row[1].S)["name"]))
		if key != "" {
			h := normalize.PHPStringToInt(row[2].S)
			if d.reporterPorts[h] == nil {
				d.reporterPorts[h] = map[int64]string{}
			}
			d.reporterPorts[h][row[0].Int()] = key
		}
	}
}

// OwnPortKey: `port:<hostid>:<port name key>:<name key>` of a claim at a reporter port, nil when either has no name.
func (r *Run) OwnPortKey(hostid, localPort int64, claimName string) *string {
	nameKey := normalize.AddressNameKey(claimName)
	r.loadReporterPorts()
	portKey := r.dec.reporterPorts[hostid][localPort]
	if nameKey == "" || portKey == "" {
		return nil
	}
	k := "port:" + i64(hostid) + ":" + portKey + ":" + nameKey
	return &k
}

// PortClassDevices: the Devices without a chassis that the other `port:` keys of the class of ownKey find (2.126).
func (r *Run) PortClassDevices(ownKey string) []int64 {
	r.loadReporterPorts()
	found := map[int64]bool{}
	var order []int64
	for _, key := range r.dec.portClass[ownKey] {
		parts := strings.SplitN(key, ":", 3)
		var hostid int64
		rest := ""
		if len(parts) > 1 {
			hostid = normalize.PHPStringToInt(parts[1])
		}
		if len(parts) > 2 {
			rest = parts[2]
		}
		ports := r.dec.reporterPorts[hostid]
		pids := make([]int64, 0, len(ports))
		for p := range ports {
			pids = append(pids, p)
		}
		sort.Slice(pids, func(i, j int) bool { return pids[i] < pids[j] })
		for _, pid := range pids {
			pk := ports[pid]
			if !strings.HasPrefix(rest, pk+":") {
				continue
			}
			nk := rest[len(pk)+1:]
			devs := r.PortScope[pid]
			dids := make([]int64, 0, len(devs))
			for id := range devs {
				dids = append(dids, id)
			}
			sort.Slice(dids, func(i, j int) bool { return dids[i] < dids[j] })
			for _, id := range dids {
				if normalize.AddressNameKey(devs[id].Name) == nk && !found[id] {
					found[id] = true
					order = append(order, id)
				}
			}
		}
	}
	return order
}

// JoinScope: the Device found through its merge class keeps the reporter port of the claim.
func (r *Run) JoinScope(device, localPort int64) {
	before := r.NodeAttrs(device)
	ports := normalize.ScopePorts(before)
	for _, p := range ports {
		if p == localPort {
			return
		}
	}
	attrs := copyMap(before)
	attrs["scope_ports"] = int64sToAny(append(ports, localPort))
	delete(attrs, "scope_port")
	r.WriteAttrs(device, attrs, before)
}

// NoteKeptName: the name of the claim of the kept side of a `port:` merge.
func (r *Run) NoteKeptName(device, hostid, localPort int64, name string) {
	d := r.dec
	if len(d.portClass) == 0 {
		return
	}
	if _, ok := d.keptNames[device]; ok || normalize.PHPTrim(name) == "" {
		return
	}
	own := r.OwnPortKey(hostid, localPort, name)
	if own != nil {
		if _, ok := d.portClass[*own]; ok && d.primary[*own] == *own {
			d.keptNames[device] = name
		}
	}
}

// MarkPortKeys: after pass B, the `port:` key of every merged side is marked in attrs.merged_keys of the Device that holds the port it names.
func (r *Run) MarkPortKeys() {
	d := r.dec
	if len(d.portClass) == 0 {
		return
	}
	d.reporterOK = false
	r.loadReporterPorts()
	byPort := map[int64][]string{}
	pcKeys := make([]string, 0, len(d.portClass))
	for k := range d.portClass {
		pcKeys = append(pcKeys, k)
	}
	sort.Strings(pcKeys)
	for _, key := range pcKeys {
		if d.primary[key] == key {
			continue
		}
		parts := strings.SplitN(key, ":", 3)
		rest := ""
		var hostid int64
		if len(parts) > 1 {
			hostid = normalize.PHPStringToInt(parts[1])
		}
		if len(parts) > 2 {
			rest = parts[2]
		}
		for pid, pk := range d.reporterPorts[hostid] {
			if strings.HasPrefix(rest, pk+":") {
				byPort[pid] = append(byPort[pid], key)
			}
		}
	}
	if len(byPort) == 0 {
		return
	}
	for _, row := range r.query("SELECT id,attrs FROM topo_nodes WHERE type='device' ORDER BY id", 2) {
		before := DecodeMap(row[1].S)
		marked := listOfStrings(before["merged_keys"])
		var add []string
		for _, pid := range normalize.ScopePorts(before) {
			for _, k := range byPort[pid] {
				if !inStr(k, marked) {
					add = append(add, k)
				}
			}
		}
		if len(add) == 0 {
			continue
		}
		attrs := copyMap(before)
		attrs["merged_keys"] = strsToAny(uniqueStrings(append(append([]string{}, marked...), add...)))
		if !normalize.Isset(attrs, "own_name_before_merge") && len(marked) == 0 {
			if n, ok := d.keptNames[row[0].Int()]; ok {
				attrs["own_name_before_merge"] = n
			}
		}
		r.WriteAttrs(row[0].Int(), attrs, before)
	}
}

// AliasKeys: the other keys of the merge class of a key.
func (r *Run) AliasKeys(key string) []string {
	if r.dec == nil {
		return nil
	}
	return r.dec.alias[key]
}

// NoteAmbiguous: a record whose keys find several Devices (once per key).
func (r *Run) NoteAmbiguous(key string, ids []int64) {
	list, _ := r.Summary.Get("decisions_ambiguous").([]any)
	for _, e := range list {
		if e.(*OMap).Get("key") == key {
			return
		}
	}
	s := append([]int64{}, ids...)
	sort.Slice(s, func(i, j int) bool { return s[i] < s[j] })
	r.Summary.Set("decisions_ambiguous", append(list, om("key", key, "device_ids", int64sToAny(s))))
}

func (r *Run) keysOfDevice(device int64, where string) []string {
	var out []string
	for _, row := range r.query("SELECT "+r.QKey+" AS k FROM topo_identity_keys WHERE device_id="+i64(device)+where, 1) {
		out = append(out, row[0].S)
	}
	return out
}

// GiveKeys: a Device found or made by a key of a merge class holds the other keys of the class.
func (r *Run) GiveKeys(device, seenAt int64) {
	d := r.dec
	if d == nil || len(d.alias) == 0 {
		return
	}
	haveList := r.keysOfDevice(device, "")
	have := map[string]bool{}
	for _, k := range haveList {
		have[k] = true
	}
	wantedSet := map[string]bool{}
	var wanted []string
	for _, k := range haveList {
		for _, o := range d.alias[k] {
			if !have[o] && !wantedSet[o] {
				wantedSet[o] = true
				wanted = append(wanted, o)
			}
		}
	}
	if len(wanted) == 0 {
		return
	}
	before := r.NodeAttrs(device)
	attrs := copyMap(before)
	chassis := Str(attrs["chassis_id"])
	replaced := listOfStrings(attrs["replaced_chassis"])
	merged := listOfStrings(attrs["merged_keys"])
	for _, o := range wanted {
		other := false
		for _, h := range r.KeyHolders(o, false) {
			if h != device {
				other = true
			}
		}
		if other {
			continue
		}
		merged = append(merged, o)
		value := ChassisOfKey(o)
		if value == nil {
			kind := "chassis"
			if strings.HasPrefix(o, "cdp:") {
				kind = "cdp"
			}
			r.InsertKey(device, o, kind, seenAt, false)
			continue
		}
		isReplaced := *value != chassis
		r.InsertKey(device, o, "chassis", seenAt, isReplaced)
		if isReplaced && !inStr(*value, replaced) {
			replaced = append(replaced, *value)
		}
	}
	if len(replaced) > 0 {
		attrs["replaced_chassis"] = strsToAny(uniqueStrings(diffStrings(replaced, []string{chassis})))
	}
	if rc, ok := attrs["replaced_chassis"]; !ok || rc == nil || len(listOfStrings(rc)) == 0 {
		delete(attrs, "replaced_chassis")
	}
	attrs["merged_keys"] = strsToAny(uniqueStrings(merged))
	var primaryKey *string
	for _, k := range append(append([]string{}, haveList...), wanted...) {
		if primaryKey == nil {
			if p, ok := d.primary[k]; ok {
				pp := p
				primaryKey = &pp
			}
		}
	}
	var primaryValue *string
	if primaryKey != nil {
		primaryValue = ChassisOfKey(*primaryKey)
	}
	isReporter := len(r.query("SELECT 1 FROM topo_nodes WHERE id="+i64(device)+" AND represented_by_matched_by='reporter_self' AND represented_by_node_id IS NOT NULL", 1)) > 0
	if primaryValue != nil && *primaryValue != chassis && !isReporter && r.Data.DeviceHoldsKey(device, *primaryKey) {
		attrs["chassis_id"] = *primaryValue
		if reMacAnyCase.MatchString(*primaryValue) {
			attrs["mac"] = normalize.ASCIILower(*primaryValue)
		} else {
			attrs["mac"] = nil
		}
		var rep []string
		for _, ck := range r.keysOfDevice(device, " AND kind='chassis'") {
			v := ChassisOfKey(ck)
			if v == nil {
				continue
			}
			flag := "1"
			if *v == *primaryValue {
				flag = "0"
			}
			r.exec("UPDATE topo_identity_keys SET replaced=" + flag + " WHERE device_id=" + i64(device) + " AND " + r.QKey + "=" + r.DB.Quote(ck))
			r.Data.RefreshDeviceKeys(device)
			if *v != *primaryValue {
				rep = append(rep, *v)
			}
		}
		attrs["replaced_chassis"] = strsToAny(uniqueStrings(rep))
		if len(rep) == 0 {
			delete(attrs, "replaced_chassis")
		}
	}
	r.WriteAttrs(device, attrs, before)
}

// ReleaseKeys: Separation (§6.7.8): a key that a merge gave and that no record names any more is released.
func (r *Run) ReleaseKeys() {
	d := r.dec
	for _, row := range r.query("SELECT id,attrs FROM topo_nodes WHERE type='device' AND (JSON_EXTRACT(attrs,'$.merged_keys') IS NOT NULL)", 2) {
		r.tick()
		device := row[0].Int()
		attrs := DecodeMap(row[1].S)
		merged := listOfStrings(attrs["merged_keys"])
		if len(merged) == 0 {
			continue
		}
		held := map[string]bool{}
		for _, k := range r.keysOfDevice(device, "") {
			held[k] = true
		}
		var keep, release []string
		for _, k := range merged {
			if strings.HasPrefix(k, "port:") {
				if _, ok := d.portClass[k]; ok {
					keep = append(keep, k)
				} else {
					release = append(release, k)
				}
				continue
			}
			others := diffStrings(d.alias[k], merged)
			any := false
			for _, o := range others {
				if held[o] {
					any = true
				}
			}
			if any {
				keep = append(keep, k)
			} else {
				release = append(release, k)
			}
		}
		if len(release) == 0 {
			continue
		}
		before := copyMap(attrs)
		replaced := listOfStrings(attrs["replaced_chassis"])
		scope := normalize.ScopePorts(attrs)
		origScope := append([]int64{}, scope...)
		for _, k := range release {
			if !strings.HasPrefix(k, "port:") || len(scope) == 0 {
				continue
			}
			r.loadReporterPorts()
			parts := strings.SplitN(k, ":", 3)
			rest := ""
			var hostid int64
			if len(parts) > 1 {
				hostid = normalize.PHPStringToInt(parts[1])
			}
			if len(parts) > 2 {
				rest = parts[2]
			}
			for pid, pk := range d.reporterPorts[hostid] {
				if strings.HasPrefix(rest, pk+":") {
					var s []int64
					for _, p := range scope {
						if p != pid {
							s = append(s, p)
						}
					}
					scope = s
				}
			}
		}
		if fmt.Sprint(scope) != fmt.Sprint(origScope) {
			delete(attrs, "scope_port")
			if len(scope) > 0 {
				attrs["scope_ports"] = int64sToAny(scope)
			} else {
				delete(attrs, "scope_ports")
			}
		}
		for _, k := range release {
			r.exec("DELETE FROM topo_identity_keys WHERE device_id=" + i64(device) + " AND " + r.QKey + "=" + r.DB.Quote(k))
			r.Data.RefreshDeviceKeys(device)
			if v := ChassisOfKey(k); v != nil {
				replaced = diffStrings(replaced, []string{*v})
			}
		}
		attrs["replaced_chassis"] = strsToAny(replaced)
		if n := r.query("SELECT COUNT(*) FROM topo_identity_keys WHERE device_id="+i64(device)+" AND kind='chassis' AND replaced=0", 1); n[0][0].Int() == 0 {
			for _, ck := range r.keysOfDevice(device, " AND kind='chassis' AND replaced=1 ORDER BY "+r.QKey) {
				v := ChassisOfKey(ck)
				if v == nil {
					continue
				}
				r.exec("UPDATE topo_identity_keys SET replaced=0 WHERE device_id=" + i64(device) + " AND " + r.QKey + "=" + r.DB.Quote(ck))
				r.Data.RefreshDeviceKeys(device)
				attrs["chassis_id"] = *v
				if reMacAnyCase.MatchString(*v) {
					attrs["mac"] = normalize.ASCIILower(*v)
				} else {
					attrs["mac"] = nil
				}
				replaced = diffStrings(replaced, []string{*v})
				attrs["replaced_chassis"] = strsToAny(replaced)
				break
			}
		}
		if len(replaced) == 0 {
			delete(attrs, "replaced_chassis")
		}
		if len(keep) > 0 {
			attrs["merged_keys"] = strsToAny(keep)
		} else {
			delete(attrs, "merged_keys")
			if normalize.Isset(attrs, "own_name_before_merge") {
				attrs["sysname"] = Str(attrs["own_name_before_merge"])
				delete(attrs, "own_name_before_merge")
			}
		}
		r.WriteAttrs(device, attrs, before)
	}
}

// DevicesOf: the Devices that a key (or any key of its class) finds.
func (r *Run) DevicesOf(key string) []int64 {
	if IsPortKey(key) {
		r.loadPortKeyed()
		return r.dec.portKeyed[key]
	}
	ids := append([]int64{}, r.KeyHolders(key, false)...)
	for _, o := range r.dec.alias[key] {
		ids = append(ids, r.KeyHolders(o, false)...)
	}
	var out []int64
	for _, id := range ids {
		out = appendUnique(out, id)
	}
	return out
}

func (r *Run) loadPortKeyed() {
	d := r.dec
	if d.portKeyedOK {
		return
	}
	d.portKeyedOK = true
	d.portKeyed = map[string][]int64{}
	hasKey := map[int64]bool{}
	for _, row := range r.query("SELECT DISTINCT device_id FROM topo_identity_keys", 1) {
		hasKey[row[0].Int()] = true
	}
	type pr struct {
		hostid int64
		name   string
	}
	ports := map[int64]pr{}
	for _, row := range r.query("SELECT p.id,p.attrs,h.host_ref FROM topo_nodes p JOIN topo_nodes d ON d.id=p.device_id JOIN topo_nodes h ON h.id=d.represented_by_node_id AND h.type='host' WHERE p.type='port'", 3) {
		ports[row[0].Int()] = pr{normalize.PHPStringToInt(row[2].S), Str(DecodeMap(row[1].S)["name"])}
	}
	for _, row := range r.query("SELECT id,attrs FROM topo_nodes WHERE type='device' ORDER BY id", 2) {
		id := row[0].Int()
		if hasKey[id] {
			continue
		}
		attrs := DecodeMap(row[1].S)
		nk := normalize.AddressNameKey(Str(attrs["sysname"]))
		if nk == "" {
			continue
		}
		for _, pid := range normalize.ScopePorts(attrs) {
			if p, ok := ports[pid]; ok {
				if pk := normalize.AddressNameKey(p.name); pk != "" {
					k := "port:" + strconv.FormatInt(p.hostid, 10) + ":" + pk + ":" + nk
					d.portKeyed[k] = append(d.portKeyed[k], id)
				}
			}
		}
	}
}

// ApplyOperatorRecords: `associate` and `accept_chassis`, after pass B.
func (r *Run) ApplyOperatorRecords() {
	r.MarkPortKeys()
	for _, rec := range r.dec.records {
		r.tick()
		switch rec.Kind {
		case KindAssociate:
			ids := r.DevicesOf(rec.KeyA)
			if len(ids) > 1 {
				r.NoteAmbiguous(rec.KeyA, ids)
				continue
			}
			if len(ids) == 0 {
				continue
			}
			var target int64
			switch {
			case rec.HostID != nil:
				if len(r.query("SELECT 1 FROM hosts WHERE hostid="+i64(*rec.HostID), 1)) == 0 {
					continue
				}
				target = r.FindOrCreateHostNode(i64(*rec.HostID))
			case rec.ProxyID != nil:
				target = r.findOrCreateProxyNode(i64(*rec.ProxyID))
			default:
				continue
			}
			r.Promote(ids[0], target, "manual")
		case KindAcceptChassis:
			r.applyAcceptChassis(rec)
		}
	}
}

func (r *Run) findOrCreateProxyNode(proxyid string) int64 {
	if f := r.query("SELECT id FROM topo_nodes WHERE type='proxy' AND proxy_ref="+r.DB.Quote(proxyid), 1); len(f) > 0 {
		return f[0][0].Int()
	}
	r.exec("INSERT INTO topo_nodes (type,attrs,created_at,updated_at) VALUES ('proxy','{}'," + i64(r.Now) + "," + i64(r.Now) + ")")
	id := r.lastInsertID()
	r.Data.NoteNodeInserted(id, "proxy", nil, "{}")
	r.exec("UPDATE topo_nodes SET proxy_ref=" + r.DB.Quote(proxyid) + " WHERE id=" + i64(id))
	return id
}

func (r *Run) applyAcceptChassis(rec *Record) {
	oldKey := rec.KeyA
	newKey := ""
	if rec.KeyB != nil {
		newKey = *rec.KeyB
	}
	oldChassis := ChassisOfKey(oldKey)
	if newKey == "" || oldChassis == nil || ChassisOfKey(newKey) == nil {
		return
	}
	ids := r.KeyHolders(newKey, false)
	if len(ids) != 1 {
		if len(ids) > 1 {
			r.NoteAmbiguous(newKey, ids)
		}
		return
	}
	device := ids[0]
	for _, h := range append(r.KeyHolders(oldKey, true), r.KeyHolders(oldKey, false)...) {
		if h != device {
			return
		}
	}
	before := r.NodeAttrs(device)
	attrs := copyMap(before)
	replaced := listOfStrings(attrs["replaced_chassis"])
	if !inStr(*oldChassis, replaced) && *oldChassis != Str(attrs["chassis_id"]) {
		attrs["replaced_chassis"] = strsToAny(append(replaced, *oldChassis))
	}
	r.WriteAttrs(device, attrs, before)
	if r.Data.DeviceHoldsKey(device, oldKey) {
		r.exec("UPDATE topo_identity_keys SET replaced=1 WHERE device_id=" + i64(device) + " AND " + r.QKey + "=" + r.DB.Quote(oldKey))
		r.Data.RefreshDeviceKeys(device)
	} else {
		r.InsertKey(device, oldKey, "chassis", r.Now, true)
	}
}

// DismissedPairs: the Device pairs that the not_same records name: "a|b" (a < b) => the record.
func (r *Run) DismissedPairs() map[string]*Record {
	pairs := map[string]*Record{}
	var ns []*Record
	for _, rec := range r.dec.records {
		if rec.Kind == KindNotSame && rec.KeyB != nil {
			ns = append(ns, rec)
		}
	}
	for n, p := range NotSamePairs(r.dec.records, r.dec.classes) {
		r.tick()
		var a, b []int64
		for _, k := range p[0] {
			a = append(a, r.DevicesOf(k)...)
		}
		for _, k := range p[1] {
			b = append(b, r.DevicesOf(k)...)
		}
		var rec *Record
		if n < len(ns) {
			rec = ns[n]
		}
		for _, x := range uniq64(a) {
			for _, y := range uniq64(b) {
				if x != y {
					lo, hi := x, y
					if lo > hi {
						lo, hi = hi, lo
					}
					pairs[i64(lo)+"|"+i64(hi)] = rec
				}
			}
		}
	}
	return pairs
}

func uniq64(a []int64) []int64 {
	var out []int64
	for _, x := range a {
		out = appendUnique(out, x)
	}
	return out
}
