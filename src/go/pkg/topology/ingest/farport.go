/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

// The port of IngestFarPort.php: the far port (§6.7.2), pseudo ports (§6.6), the port class. classifyCandidates is in
// farport_classify.go (pass B).

import (
	"fmt"
	"hash/crc32"
	"regexp"
	"strings"

	"golang.zabbix.com/agent2/pkg/topology/normalize"
)

// The port classes (TOPO_PORT_CLASSES, TOPO_PORT_CLASS_LAG, TOPO_PORT_CLASS_VIRTUAL, TOPO_MGMT_NAME_PREFIXES).
var (
	PortClasses      = []string{"physical", "lag", "mgmt", "virtual"}
	PortClassLag     = []int64{161}
	PortClassVirtual = []int64{24, 53, 131, 135, 136, 150, 166, 209}
	MgmtNamePrefixes = []string{"mgmt", "management", "fxp0", "me0", "oob"}
	reAllDigits      = regexp.MustCompile(`^[0-9]+$`)
)

// NormalizePortName: the name key of a port name (normalization §4.6); "" = no key.
func NormalizePortName(name string) string {
	if k := normalize.NameKey(name); k != nil {
		return *k
	}
	return ""
}

// PseudoLocalIfIndex: the ifIndex of a far port when the advertisement carries one (subtype local, numeric id).
func PseudoLocalIfIndex(remotePortID, subtype *string) *int64 {
	if subtype != nil && *subtype == "local" && remotePortID != nil {
		return normalize.NumericID(*remotePortID)
	}
	return nil
}

func inInt(v int64, list []int64) bool {
	for _, x := range list {
		if x == v {
			return true
		}
	}
	return false
}

// IfType: the class of a port (§6.6 "Port class").
func IfType(value, name string) string {
	value = normalize.PHPTrim(value)
	if inStr(value, PortClasses) {
		return value
	}
	if reAllDigits.MatchString(value) {
		n := normalize.PHPStringToInt(value)
		if inInt(n, PortClassLag) {
			return "lag"
		}
		if inInt(n, PortClassVirtual) {
			return "virtual"
		}
	}
	normalized := NormalizePortName(name)
	for _, p := range MgmtNamePrefixes {
		if normalized != "" && strings.HasPrefix(normalized, p) {
			return "mgmt"
		}
	}
	return "physical"
}

// Status: IF-MIB 1 = up; everything else is down.
func Status(v string) string {
	if v == "1" || v == "up" {
		return "up"
	}
	return "down"
}

type pseudoSeen struct {
	outcome string
	index   int // -1: not in the list
}

var pseudoPriority = map[string]int{"ambiguous": 1, "move_failed": 2, "kept_manual": 3, "converted": 4, "removed": 5}

// PseudoNote: each pseudo port is counted once, under the first reason that applies.
func (r *Run) PseudoNote(outcome string, device, port int64, name string, extra *OMap) {
	if r.pseudoSeen == nil {
		r.pseudoSeen = map[int64]*pseudoSeen{}
	}
	list := r.Summary.Get("pseudo_ports").([]any)
	if s, ok := r.pseudoSeen[port]; ok {
		if pseudoPriority[outcome] < pseudoPriority[s.outcome] {
			r.Summary.Set("pseudo_ports_"+s.outcome, Int(r.Summary.Get("pseudo_ports_"+s.outcome))-1)
			r.incSummary("pseudo_ports_" + outcome)
			if s.index >= 0 {
				before := list[s.index].(*OMap)
				also, _ := before.Get("also").(*OMap)
				if also == nil {
					also = NewOMap()
				}
				rest := NewOMap()
				for _, k := range before.Keys {
					if k != "outcome" && k != "device_id" && k != "port_id" && k != "name" && k != "also" {
						rest.Set(k, before.Vals[k])
					}
				}
				also.Set(Str(before.Get("outcome")), rest)
				e := pseudoEntry(outcome, device, port, name, extra)
				e.Set("also", also)
				list[s.index] = e
			}
			s.outcome = outcome
		} else if s.index >= 0 {
			e := list[s.index].(*OMap)
			also, _ := e.Get("also").(*OMap)
			if also == nil {
				also = NewOMap()
				e.Set("also", also)
			}
			if extra == nil {
				extra = NewOMap()
			}
			also.Set(outcome, extra)
		}
		return
	}
	r.incSummary("pseudo_ports_" + outcome)
	index := -1
	if len(list) < 200 {
		list = append(list, pseudoEntry(outcome, device, port, name, extra))
		r.Summary.Set("pseudo_ports", list)
		index = len(list) - 1
	}
	r.pseudoSeen[port] = &pseudoSeen{outcome, index}
}

func pseudoEntry(outcome string, device, port int64, name string, extra *OMap) *OMap {
	e := NewOMap()
	e.Set("outcome", outcome)
	e.Set("device_id", device)
	e.Set("port_id", port)
	e.Set("name", name)
	if extra != nil {
		for _, k := range extra.Keys {
			if _, ok := e.Vals[k]; !ok {
				e.Set(k, extra.Vals[k])
			}
		}
	}
	return e
}

func om(kv ...any) *OMap {
	o := NewOMap()
	for i := 0; i+1 < len(kv); i += 2 {
		o.Set(kv[i].(string), kv[i+1])
	}
	return o
}

// MergePseudoPort: a pseudo port of the reporter's Device that stands for the real port just upserted is merged into it.
func (r *Run) MergePseudoPort(device, realPort int64, realName string) {
	key := NormalizePortName(realName)
	var matches []PseudoPort
	for _, p := range r.Data.PseudoPorts(device, realPort) {
		n := ""
		if p.Name != nil {
			n = *p.Name
		}
		if NormalizePortName(n) == key {
			matches = append(matches, p)
		}
	}
	if len(matches) != 1 {
		if len(matches) > 1 {
			for _, m := range matches {
				r.PseudoNote("ambiguous", device, m.ID, nameOf(m.Name), om("real_port_id", realPort, "real_port", realName))
			}
		}
		return
	}
	pseudo := matches[0].ID
	allRepointed := true
	for _, e := range r.query(fmt.Sprintf("SELECT id,src_id,dst_id,attrs FROM topo_edges WHERE type='physical_link' AND (src_id=%d OR dst_id=%d)", pseudo, pseudo), 4) {
		eid, src, dst := e[0].Int(), e[1].Int(), e[2].Int()
		other := src
		if src == pseudo {
			other = dst
		}
		if other == realPort {
			r.exec("DELETE FROM topo_edges WHERE id=" + i64(eid))
			r.Data.InvalidateEdges()
			continue
		}
		pseudoWasSrc := src == pseudo
		newSrc, newDst := realPort, other
		if other < realPort {
			newSrc, newDst = other, realPort
		}
		realIsSrc := newSrc == realPort
		attrs := DecodeMap(e[3].S)
		_, hs := attrs["last_seen_src"]
		_, hd := attrs["last_seen_dst"]
		if pseudoWasSrc != realIsSrc && (hs || hd) {
			attrs["last_seen_src"], attrs["last_seen_dst"] = attrs["last_seen_dst"], attrs["last_seen_src"]
		}
		if len(r.query(fmt.Sprintf("SELECT id FROM topo_edges WHERE type='physical_link' AND src_id=%d AND dst_id=%d AND id!=%d", newSrc, newDst, eid), 1)) > 0 {
			r.exec("DELETE FROM topo_edges WHERE id=" + i64(eid))
			r.Data.InvalidateEdges()
			continue
		}
		occupied := false
		for _, o := range r.query(fmt.Sprintf("SELECT id,attrs FROM topo_edges WHERE id!=%d AND ((type='physical_link' AND (src_id=%d OR dst_id=%d)) OR (type='device_link' AND src_id=%d))", eid, realPort, realPort, realPort), 2) {
			if !normalize.Isset(DecodeMap(o[1].S), "superseded_at") {
				occupied = true
			}
		}
		if occupied {
			r.PseudoNote("move_failed", device, pseudo, nameOf(matches[0].Name), om("edge_id", eid, "real_port_id", realPort, "real_port", realName))
			allRepointed = false
			continue
		}
		if _, err := r.DB.Exec(fmt.Sprintf("UPDATE topo_edges SET src_id=%d,dst_id=%d,attrs=%s WHERE id=%d", newSrc, newDst, r.DB.Quote(Encode(attrs)), eid)); err != nil {
			r.PseudoNote("move_failed", device, pseudo, nameOf(matches[0].Name), om("edge_id", eid, "error", err.Error()))
			allRepointed = false
		}
		r.Data.InvalidateEdges()
	}
	if !allRepointed {
		return
	}
	r.exec("DELETE FROM topo_nodes WHERE id=" + i64(pseudo) + " AND type='port'")
	r.Data.NoteNodeDeleted(pseudo)
	fmt.Printf("OK: merged pseudo-Port #%d into real Port #%d ('%s') on device #%d\n", pseudo, realPort, realName, device)
}

func nameOf(p *string) string {
	if p == nil {
		return ""
	}
	return *p
}

// FarPortResult is the far port of a neighbor row on a reporter: one Port, shared, or none.
type FarPortResult struct {
	Port   *int64
	Shared bool
}

// IdentifyFarPort: §6.7.2, the far port of a neighbor row on a far Device with authoritative ports.
func (r *Run) IdentifyFarPort(device int64, row Map) FarPortResult {
	ports := r.Data.RealPorts(device)
	byName := func(name string) []int64 {
		key := NormalizePortName(name)
		if key == "" {
			return nil
		}
		var out []int64
		for _, p := range ports {
			if NormalizePortName(Str(p.Attrs["name"])) == key {
				out = append(out, p.ID)
			}
		}
		return out
	}
	remPort, desc, typ := Str(row["rem_port"]), Str(row["rem_port_desc"]), Str(row["rem_port_type"])
	source := "lldp"
	if normalize.Isset(row, "source") {
		source = Str(row["source"])
	}
	var primary []int64
	if remPort != "" {
		switch {
		case source == "cdp" || typ == "interfaceName":
			primary = byName(remPort)
		case typ == "macAddress":
			macs := make([]*string, len(ports))
			for i, p := range ports {
				m := normalize.ASCIILower(Str(p.Attrs["mac"]))
				macs[i] = &m
			}
			if i := normalize.PortMac(normalize.ASCIILower(remPort), macs); i >= 0 {
				primary = []int64{ports[i].ID}
			}
		case typ == "local" && normalize.NumericID(remPort) != nil:
			var byDesc []int64
			if desc != "" {
				byDesc = byName(desc)
			}
			if len(byDesc) == 1 {
				primary = byDesc
			} else {
				n := *normalize.NumericID(remPort)
				for _, p := range ports {
					if Int(p.Attrs["if_index"]) == n {
						primary = append(primary, p.ID)
					}
				}
				if len(primary) == 0 {
					primary = byName(remPort)
				}
			}
		default:
			primary = byName(remPort)
		}
	}
	if len(primary) > 1 {
		return FarPortResult{Shared: true}
	}
	if len(primary) == 1 {
		return FarPortResult{Port: &primary[0]}
	}
	if desc != "" {
		fb := byName(desc)
		if len(fb) > 1 {
			return FarPortResult{Shared: true}
		}
		if len(fb) == 1 {
			return FarPortResult{Port: &fb[0]}
		}
	}
	return FarPortResult{}
}

// FarPseudoName: the name of the pseudo port of a far Device that is not a reporter (§6.7.2).
func FarPseudoName(row Map) string {
	remPort, desc, typ := Str(row["rem_port"]), Str(row["rem_port_desc"]), Str(row["rem_port_type"])
	source := "lldp"
	if normalize.Isset(row, "source") {
		source = Str(row["source"])
	}
	byPortID := source == "cdp" || typ == "interfaceName" || (typ == "local" && normalize.NumericID(remPort) == nil)
	if byPortID {
		if remPort != "" {
			return remPort
		}
		return desc
	}
	if desc != "" {
		return desc
	}
	return remPort
}

// ConvertLeftoverPseudoPorts: a Device with real ports keeps no pseudo port; its discovered links become device_links.
func (r *Run) ConvertLeftoverPseudoPorts(device int64) {
	if !r.Data.HasRealPort(device) {
		return
	}
	type pp struct {
		id   int64
		name string
	}
	var ports []pp
	for _, p := range r.Data.PseudoPorts(device, 0) {
		ports = append(ports, pp{p.ID, Str(r.Data.Attrs(p.ID)["name"])})
	}
	for _, p := range ports {
		if err := r.Ctx.Tick(); err != nil {
			panic(runError{err})
		}
		converted, links := int64(0), 0
		var keptManual, failed []any
		for _, e := range r.query(fmt.Sprintf("SELECT id,src_id,dst_id,attrs FROM topo_edges WHERE type='physical_link' AND (src_id=%d OR dst_id=%d) ORDER BY id", p.id, p.id), 4) {
			links++
			eid := e[0].Int()
			attrs := DecodeMap(e[3].S)
			via, ok := attrs["discovered_via"]
			if !ok || via == nil || via == "manual" {
				keptManual = append(keptManual, eid)
				continue
			}
			pseudoIsSrc := e[1].Int() == p.id
			other := e[1].Int()
			if pseudoIsSrc {
				other = e[2].Int()
			}
			if len(r.query(fmt.Sprintf("SELECT 1 FROM topo_edges WHERE type='device_link' AND src_id=%d AND dst_id=%d", other, device), 1)) > 0 {
				failed = append(failed, eid)
				continue
			}
			hint := Map{}
			if o := r.query(fmt.Sprintf("SELECT remote_attrs FROM topo_observations WHERE local_port_id=%d AND device_id=%d AND outcome<>'old_snapshot' ORDER BY last_seen DESC,id DESC LIMIT 1", other, device), 1); len(o) > 0 {
				adv := DecodeMap(o[0][0].S)
				for _, k := range []string{"rem_port", "rem_port_desc", "rem_port_type"} {
					if v, ok := adv[k]; ok && v != nil && v != "" {
						hint[k] = v
					}
				}
			}
			if len(hint) == 0 {
				hint = Map{"rem_port_desc": p.name}
			}
			otherKey, pseudoKey := "last_seen_src", "last_seen_dst"
			if pseudoIsSrc {
				otherKey, pseudoKey = "last_seen_dst", "last_seen_src"
			}
			otherSide, pseudoSide := Int(attrs[otherKey]), Int(attrs[pseudoKey])
			nw := Map{"discovered_via": attrs["discovered_via"], "far_port_reason": "port_unmatched", "far_port_hint": hint}
			if otherSide > 0 {
				nw["last_seen_src"] = otherSide
			}
			if pseudoSide > 0 {
				nw["last_seen_dst"] = pseudoSide
			}
			nw["last_seen"] = max64(max64(otherSide, pseudoSide), Int(attrs["last_seen"]))
			if normalize.Isset(attrs, "superseded_at") {
				nw["superseded_at"] = attrs["superseded_at"]
			}
			if err := r.ValidateEdge("device_link", other, device, nw); err != nil {
				panic(runError{err})
			}
			r.exec(fmt.Sprintf("UPDATE topo_edges SET type='device_link',src_id=%d,dst_id=%d,attrs=%s WHERE id=%d", other, device, r.DB.Quote(Encode(nw)), eid))
			r.Data.InvalidateEdges()
			converted++
		}
		if len(keptManual) > 0 {
			r.PseudoNote("kept_manual", device, p.id, p.name, om("edge_ids", keptManual))
		}
		if len(failed) > 0 {
			r.PseudoNote("move_failed", device, p.id, p.name, om("edge_ids", failed))
		}
		if len(keptManual) > 0 || len(failed) > 0 {
			continue
		}
		r.exec("DELETE FROM topo_nodes WHERE id=" + i64(p.id) + " AND type='port'")
		r.Data.NoteNodeDeleted(p.id)
		outcome := "removed"
		if links > 0 {
			outcome = "converted"
		}
		r.PseudoNote(outcome, device, p.id, p.name, om("links", converted))
	}
}

// AllocPseudoIndex: a negative if_index for a pseudo port from the crc32 of its name key, moved down past the indexes in use.
func (r *Run) AllocPseudoIndex(device int64, key string) int64 {
	index := -(int64(crc32.ChecksumIEEE([]byte(key))%999999) + 1)
	for tries := 0; tries < 1000; tries, index = tries+1, index-1 {
		if _, ok := r.Data.FindPort(device, index); !ok {
			break
		}
	}
	return index
}

// ReindexPseudoPorts: pseudo ports with a positive allocated if_index move to a negative one (§6.6).
func (r *Run) ReindexPseudoPorts() {
	for _, row := range r.query("SELECT id,device_id,attrs FROM topo_nodes WHERE type='port' AND device_id IS NOT NULL AND (JSON_UNQUOTE(JSON_EXTRACT(attrs,'$.pseudo'))='true')"+
		" AND CAST(JSON_UNQUOTE(JSON_EXTRACT(attrs,'$.if_index')) AS SIGNED)>0 ORDER BY id", 3) {
		attrs := DecodeMap(row[2].S)
		if !phpEmpty(attrs["local_ifindex"]) || Str(attrs["name"]) == Str(attrs["if_index"]) {
			continue
		}
		attrs["if_index"] = r.AllocPseudoIndex(row[1].Int(), NormalizePortName(Str(attrs["name"])))
		js := Encode(attrs)
		r.exec("UPDATE topo_nodes SET attrs=" + r.DB.Quote(js) + ",updated_at=" + i64(r.Now) + " WHERE id=" + row[0].S)
		r.Data.NoteNodeAttrs(row[0].Int(), js)
		r.incSummary("pseudo_ports_reindexed")
	}
}
