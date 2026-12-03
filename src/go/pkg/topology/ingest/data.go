/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

// The port of IngestData.php (task 154, D37): the data that a run asks for again and again, read once and kept up to
// date by the writes of the run (each writer calls the matching note…() method). Each answer is the answer that the
// statement it replaces gave: the lowest id where a statement without ORDER BY could answer with any row, the casts
// of TopologyJson.

import (
	"encoding/json"
	"math"
	"sort"
	"strconv"

	"golang.zabbix.com/agent2/pkg/zbxtopodb"
)

// ObsRow is a row of topo_observations as the run reads it.
type ObsRow struct {
	ID             int64
	ItemID         int64
	LocalPortRef   string
	LocalPortID    *int64
	RemoteKey      string
	RemoteAttrs    string // JSON text
	Outcome        string
	EdgeID         *int64
	DeviceID       *int64
	LinkPrecision  *string
	FarPortReason  *string
	PrecisionLower int64
	LastSeen       int64
}

type portInfo struct {
	ifIndex *int64
	pseudo  bool
	real    bool
	name    *string
}

type keyState struct {
	kind     string
	replaced int
}

// Data is IngestData.
type Data struct {
	run    *Run
	loaded bool

	typ        map[int64]string
	deviceID   map[int64]*int64
	raw        map[int64]string
	decoded    map[int64]Map
	lagID      map[int64]*int64
	lagCount   map[int64]int64
	owner      map[int64][2]any // [*int64 target, *string matched_by]
	reprTarget map[int64]int64
	portsOf    map[int64]map[int64]bool
	portInfo   map[int64]map[int64]portInfo
	keyHolders map[string]map[int]map[int64]bool
	devKeys    map[int64]map[string]keyState
	obs        map[string]*ObsRow
	obsClaim   map[int64]string
	obsOfItem  map[int64]map[int64]bool

	edgesLoaded bool
	edgeByEnds  map[string]int64
	edgeRaw     map[int64]string

	Loads int
}

func optInt(f zbxtopodb.Field) *int64 {
	if !f.Valid {
		return nil
	}
	v := f.Int()
	return &v
}

func optStr(f zbxtopodb.Field) *string {
	if !f.Valid {
		return nil
	}
	s := f.S
	return &s
}

// Invalidate forgets everything (a rolled back transaction, a bulk rewrite).
func (d *Data) Invalidate() {
	d.loaded = false
	d.InvalidateEdges()
	d.typ, d.deviceID, d.raw, d.decoded, d.lagID, d.lagCount = nil, nil, nil, nil, nil, nil
	d.owner, d.reprTarget, d.portsOf, d.portInfo, d.keyHolders, d.devKeys = nil, nil, nil, nil, nil, nil
	d.obs, d.obsClaim, d.obsOfItem = nil, nil, nil
}

func (d *Data) ensure() error {
	if d.loaded {
		return nil
	}
	d.loaded = true
	d.Loads++
	d.typ, d.deviceID, d.raw, d.decoded = map[int64]string{}, map[int64]*int64{}, map[int64]string{}, map[int64]Map{}
	d.lagID, d.lagCount, d.owner, d.reprTarget = map[int64]*int64{}, map[int64]int64{}, map[int64][2]any{}, map[int64]int64{}
	d.portsOf, d.portInfo = map[int64]map[int64]bool{}, map[int64]map[int64]portInfo{}
	d.keyHolders, d.devKeys = map[string]map[int]map[int64]bool{}, map[int64]map[string]keyState{}
	d.obs, d.obsClaim, d.obsOfItem = map[string]*ObsRow{}, map[int64]string{}, map[int64]map[int64]bool{}
	db := d.run.DB
	rows, err := db.Query("SELECT id,type,device_id,lag_id,represented_by_node_id,represented_by_matched_by,attrs FROM topo_nodes ORDER BY id", 7)
	if err != nil {
		return err
	}
	for _, r := range rows {
		id := r[0].Int()
		d.typ[id] = r[1].S
		d.raw[id] = r[6].S
		switch r[1].S {
		case "port":
			dev := optInt(r[2])
			d.deviceID[id] = dev
			lag := optInt(r[3])
			d.lagID[id] = lag
			if lag != nil {
				d.lagCount[*lag]++
			}
			if dev != nil {
				if d.portsOf[*dev] == nil {
					d.portsOf[*dev] = map[int64]bool{}
				}
				d.portsOf[*dev][id] = true
			}
		case "device":
			d.owner[id] = [2]any{optInt(r[4]), optStr(r[5])}
			if r[4].Valid {
				if _, ok := d.reprTarget[r[4].Int()]; !ok {
					d.reprTarget[r[4].Int()] = id
				}
			}
		}
	}
	rows, err = db.Query("SELECT device_id,"+d.run.QKey+",kind,replaced FROM topo_identity_keys ORDER BY device_id", 4)
	if err != nil {
		return err
	}
	for _, r := range rows {
		dev := r[0].Int()
		if _, ok := d.typ[dev]; ok {
			d.addKey(dev, r[1].S, r[2].S, int(r[3].Int()))
		}
	}
	rows, err = db.Query("SELECT id,itemid,local_port_ref,local_port_id,remote_key,remote_attrs,outcome,edge_id,device_id,link_precision,far_port_reason,precision_lower,last_seen FROM topo_observations", 13)
	if err != nil {
		return err
	}
	for _, r := range rows {
		d.putObservation(&ObsRow{ID: r[0].Int(), ItemID: r[1].Int(), LocalPortRef: r[2].S, LocalPortID: optInt(r[3]), RemoteKey: r[4].S, RemoteAttrs: r[5].S,
			Outcome: r[6].S, EdgeID: optInt(r[7]), DeviceID: optInt(r[8]), LinkPrecision: optStr(r[9]), FarPortReason: optStr(r[10]), PrecisionLower: r[11].Int(), LastSeen: r[12].Int()})
	}
	return nil
}

func (d *Data) must() {
	if err := d.ensure(); err != nil {
		panic(runError{err})
	}
}

// runError carries a database error out of a deep call (the PHP code throws; a step catches it per reporter).
type runError struct{ err error }

// ---- edges ----

// InvalidateEdges forgets the edges.
func (d *Data) InvalidateEdges() {
	d.edgesLoaded = false
	d.edgeByEnds, d.edgeRaw = nil, nil
}

func (d *Data) ensureEdges() {
	if d.edgesLoaded {
		return
	}
	d.edgesLoaded = true
	d.edgeByEnds, d.edgeRaw = map[string]int64{}, map[int64]string{}
	rows, err := d.run.DB.Query("SELECT id,type,src_id,dst_id,attrs FROM topo_edges ORDER BY id", 5)
	if err != nil {
		panic(runError{err})
	}
	for _, r := range rows {
		k := r[1].S + "\x00" + r[2].S + "\x00" + r[3].S
		if _, ok := d.edgeByEnds[k]; !ok {
			d.edgeByEnds[k] = r[0].Int()
		}
		d.edgeRaw[r[0].Int()] = r[4].S
	}
}

func endsKey(typ string, src, dst int64) string {
	return typ + "\x00" + strconv.FormatInt(src, 10) + "\x00" + strconv.FormatInt(dst, 10)
}

// EdgeByEnds: the edge of a type between two ends: id and attrs text; ok false when none.
func (d *Data) EdgeByEnds(typ string, src, dst int64) (int64, string, bool) {
	d.ensureEdges()
	id, ok := d.edgeByEnds[endsKey(typ, src, dst)]
	if !ok {
		return 0, "", false
	}
	return id, d.edgeRaw[id], true
}

// EdgeAttrsByID: the attributes of an edge, decoded; nil when there is no such edge.
func (d *Data) EdgeAttrsByID(id int64) Map {
	d.ensureEdges()
	raw, ok := d.edgeRaw[id]
	if !ok {
		return nil
	}
	return DecodeMap(raw)
}

// NoteEdgeInserted: an edge was inserted.
func (d *Data) NoteEdgeInserted(id int64, typ string, src, dst int64, attrsJSON string) {
	if !d.edgesLoaded {
		return
	}
	k := endsKey(typ, src, dst)
	if _, ok := d.edgeByEnds[k]; !ok {
		d.edgeByEnds[k] = id
	}
	d.edgeRaw[id] = attrsJSON
}

// NoteEdgeAttrs: the attributes of an edge were written.
func (d *Data) NoteEdgeAttrs(id int64, attrsJSON string) {
	if d.edgesLoaded {
		if _, ok := d.edgeRaw[id]; ok {
			d.edgeRaw[id] = attrsJSON
		}
	}
}

// ---- nodes ----

// Attrs: the attributes of a node ([] when it is not there). The caller must not keep the map across writes: it is the cached value.
func (d *Data) Attrs(id int64) Map {
	d.must()
	raw, ok := d.raw[id]
	if !ok {
		return Map{}
	}
	if m, ok := d.decoded[id]; ok {
		return copyMap(m)
	}
	m := DecodeMap(raw)
	d.decoded[id] = m
	return copyMap(m)
}

// copyMap: PHP arrays are values; a caller changes its copy, never the cached one (a deep copy of maps and lists).
func copyMap(m Map) Map {
	out := make(Map, len(m))
	for k, v := range m {
		out[k] = copyAny(v)
	}
	return out
}

func copyAny(v any) any {
	switch t := v.(type) {
	case map[string]any:
		return copyMap(t)
	case []any:
		c := make([]any, len(t))
		for i, x := range t {
			c[i] = copyAny(x)
		}
		return c
	}
	return v
}

// NodeType: the type of a node ("" when there is none).
func (d *Data) NodeType(id int64) string {
	d.must()
	return d.typ[id]
}

// DeviceOfPort: the Device of a Port; nil when it is not a Port or has none.
func (d *Data) DeviceOfPort(port int64) *int64 {
	d.must()
	if d.typ[port] != "port" {
		return nil
	}
	return d.deviceID[port]
}

// NoteNodeInserted: a node was inserted.
func (d *Data) NoteNodeInserted(id int64, typ string, deviceID *int64, attrsJSON string) {
	if !d.loaded {
		return
	}
	d.typ[id] = typ
	d.raw[id] = attrsJSON
	delete(d.decoded, id)
	switch typ {
	case "port":
		d.deviceID[id] = deviceID
		d.lagID[id] = nil
		if deviceID != nil {
			if d.portsOf[*deviceID] == nil {
				d.portsOf[*deviceID] = map[int64]bool{}
			}
			d.portsOf[*deviceID][id] = true
			if info, ok := d.portInfo[*deviceID]; ok {
				info[id] = portInfoOf(attrsJSON)
			}
		}
	case "device":
		d.owner[id] = [2]any{(*int64)(nil), (*string)(nil)}
	}
}

// NoteNodeAttrs: the attributes of a node were written.
func (d *Data) NoteNodeAttrs(id int64, attrsJSON string) {
	if !d.loaded {
		return
	}
	d.raw[id] = attrsJSON
	delete(d.decoded, id)
	if d.typ[id] == "port" {
		if dev := d.deviceID[id]; dev != nil {
			if info, ok := d.portInfo[*dev]; ok {
				info[id] = portInfoOf(attrsJSON)
			}
		}
	}
}

// NoteNodeDeleted: a node (a Port) was deleted.
func (d *Data) NoteNodeDeleted(id int64) {
	d.InvalidateEdges()
	if !d.loaded {
		return
	}
	t, ok := d.typ[id]
	if !ok {
		return
	}
	if t == "port" {
		if dev := d.deviceID[id]; dev != nil {
			delete(d.portsOf[*dev], id)
			if info, ok := d.portInfo[*dev]; ok {
				delete(info, id)
			}
		}
		if lag := d.lagID[id]; lag != nil {
			c := d.lagCount[*lag] - 1
			if c < 0 {
				c = 0
			}
			d.lagCount[*lag] = c
		}
		delete(d.deviceID, id)
		delete(d.lagID, id)
	}
	delete(d.typ, id)
	delete(d.raw, id)
	delete(d.decoded, id)
}

// NoteOwner: the Device was given a Host or Proxy.
func (d *Data) NoteOwner(device, target int64, matchedBy string) {
	if !d.loaded {
		return
	}
	t, m := target, matchedBy
	d.owner[device] = [2]any{&t, &m}
	if _, ok := d.reprTarget[target]; !ok {
		d.reprTarget[target] = device
	}
}

// OwnerOf: [the Host or Proxy node id or nil, matched_by or nil].
func (d *Data) OwnerOf(device int64) (*int64, *string) {
	d.must()
	o, ok := d.owner[device]
	if !ok {
		return nil, nil
	}
	t, _ := o[0].(*int64)
	m, _ := o[1].(*string)
	return t, m
}

// IsReporterSelf: the Device is a reporter's own.
func (d *Data) IsReporterSelf(device int64) bool {
	t, m := d.OwnerOf(device)
	return t != nil && m != nil && *m == "reporter_self"
}

// IsRepresented: a Device already represents this Host or Proxy node.
func (d *Data) IsRepresented(target int64) bool {
	d.must()
	_, ok := d.reprTarget[target]
	return ok
}

// ---- the Ports of a Device ----

// castSigned is the cast of TopologyJson::number() on a decoded value.
func castSigned(v any) int64 {
	switch t := v.(type) {
	case nil:
		return 0
	case bool, map[string]any, []any:
		return 0
	case json.Number:
		if i, err := t.Int64(); err == nil {
			return i
		}
		f, _ := t.Float64()
		return int64(math.Round(f))
	case string:
		f, err := strconv.ParseFloat(t, 64)
		if err != nil {
			return phpLeadingFloat(t)
		}
		return int64(math.Round(f))
	}
	return Int(v)
}

// phpLeadingFloat is (float) of a text: its leading number, 0 when none (then rounded).
func phpLeadingFloat(s string) int64 {
	end := 0
	for end < len(s) && (s[end] == ' ' || s[end] == '\t' || s[end] == '\n' || s[end] == '\r' || s[end] == '\v' || s[end] == '\f') {
		end++
	}
	start := end
	for i := len(s); i > start; i-- {
		if f, err := strconv.ParseFloat(s[start:i], 64); err == nil {
			return int64(math.Round(f))
		}
	}
	return 0
}

func portInfoOf(attrsJSON string) portInfo {
	a := DecodeMap(attrsJSON)
	var p portInfo
	if v, ok := a["if_index"]; ok {
		c := castSigned(v)
		p.ifIndex = &c
	}
	ps := a["pseudo"]
	p.pseudo = ps == true || ps == "true"
	p.real = ps == false || ps == "false"
	if v, ok := a["name"]; ok {
		switch v.(type) {
		case string, bool, json.Number:
			s := Str(v)
			p.name = &s
		}
	}
	return p
}

// portsOfDevice: Port id => info, the ids sorted.
func (d *Data) portsOfDevice(dev int64) ([]int64, map[int64]portInfo) {
	d.must()
	info, ok := d.portInfo[dev]
	if !ok {
		info = map[int64]portInfo{}
		for id := range d.portsOf[dev] {
			info[id] = portInfoOf(d.raw[id])
		}
		d.portInfo[dev] = info
	}
	ids := make([]int64, 0, len(info))
	for id := range info {
		ids = append(ids, id)
	}
	sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
	return ids, info
}

// FindPort: the Port of a Device with this if_index (the lowest id); 0 when none.
func (d *Data) FindPort(dev, ifIndex int64) (int64, bool) {
	ids, info := d.portsOfDevice(dev)
	for _, id := range ids {
		if p := info[id]; p.ifIndex != nil && *p.ifIndex == ifIndex {
			return id, true
		}
	}
	return 0, false
}

// PseudoPort is one pseudo Port: id and name.
type PseudoPort struct {
	ID   int64
	Name *string
}

// PseudoPorts: the pseudo Ports of a Device in the order of the ids; except: a Port that is not asked for (0: none).
func (d *Data) PseudoPorts(dev int64, except int64) []PseudoPort {
	ids, info := d.portsOfDevice(dev)
	var out []PseudoPort
	for _, id := range ids {
		if info[id].pseudo && id != except {
			out = append(out, PseudoPort{ID: id, Name: info[id].name})
		}
	}
	return out
}

// RealPort is one real Port with its attributes.
type RealPort struct {
	ID    int64
	Attrs Map
}

// RealPorts: the real Ports of a Device with their attributes, in the order of the ids.
func (d *Data) RealPorts(dev int64) []RealPort {
	ids, info := d.portsOfDevice(dev)
	var out []RealPort
	for _, id := range ids {
		if info[id].real {
			out = append(out, RealPort{ID: id, Attrs: d.Attrs(id)})
		}
	}
	return out
}

// PortIDs: the ids of all Ports of a Device, sorted.
func (d *Data) PortIDs(dev int64) []int64 {
	ids, _ := d.portsOfDevice(dev)
	return ids
}

// HasRealPort: the Device has a Port whose pseudo is false.
func (d *Data) HasRealPort(dev int64) bool {
	_, info := d.portsOfDevice(dev)
	for _, p := range info {
		if p.real {
			return true
		}
	}
	return false
}

// LagMembers: the number of Ports that have this Port as their LAG.
func (d *Data) LagMembers(lag int64) int64 {
	d.must()
	return d.lagCount[lag]
}

// RefreshDeviceLags: the LAG of the Ports of a Device was rewritten by SQL: read it again.
func (d *Data) RefreshDeviceLags(dev int64) {
	if !d.loaded {
		return
	}
	rows, err := d.run.DB.Query("SELECT id,lag_id FROM topo_nodes WHERE device_id="+strconv.FormatInt(dev, 10)+" AND type='port'", 2)
	if err != nil {
		panic(runError{err})
	}
	for _, r := range rows {
		id := r[0].Int()
		lag := optInt(r[1])
		before := d.lagID[id]
		if (before == nil && lag == nil) || (before != nil && lag != nil && *before == *lag) {
			continue
		}
		if before != nil {
			c := d.lagCount[*before] - 1
			if c < 0 {
				c = 0
			}
			d.lagCount[*before] = c
		}
		if lag != nil {
			d.lagCount[*lag]++
		}
		d.lagID[id] = lag
	}
}

// ---- identity keys ----

func (d *Data) addKey(dev int64, key, kind string, replaced int) {
	if d.keyHolders[key] == nil {
		d.keyHolders[key] = map[int]map[int64]bool{}
	}
	if d.keyHolders[key][replaced] == nil {
		d.keyHolders[key][replaced] = map[int64]bool{}
	}
	d.keyHolders[key][replaced][dev] = true
	if d.devKeys[dev] == nil {
		d.devKeys[dev] = map[string]keyState{}
	}
	d.devKeys[dev][key] = keyState{kind, replaced}
}

// KeyHolders: the Devices that hold a key, sorted.
func (d *Data) KeyHolders(key string, replaced bool) []int64 {
	d.must()
	r := 0
	if replaced {
		r = 1
	}
	var ids []int64
	for id := range d.keyHolders[key][r] {
		ids = append(ids, id)
	}
	sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
	return ids
}

// DeviceHasKind: the Device holds a key of this kind.
func (d *Data) DeviceHasKind(dev int64, kind string) bool {
	d.must()
	for _, k := range d.devKeys[dev] {
		if k.kind == kind {
			return true
		}
	}
	return false
}

// DeviceHoldsKey: the Device holds this key (in any state of replaced).
func (d *Data) DeviceHoldsKey(dev int64, key string) bool {
	d.must()
	_, ok := d.devKeys[dev][key]
	return ok
}

// DeviceKeys: the keys of a Device (key => kind, replaced).
func (d *Data) DeviceKeys(dev int64) map[string][2]any {
	d.must()
	out := map[string][2]any{}
	for k, v := range d.devKeys[dev] {
		out[k] = [2]any{v.kind, v.replaced}
	}
	return out
}

// NoteKeyInserted: a key row was inserted.
func (d *Data) NoteKeyInserted(dev int64, key, kind string, replaced bool) {
	if !d.loaded {
		return
	}
	if _, ok := d.typ[dev]; ok {
		r := 0
		if replaced {
			r = 1
		}
		d.addKey(dev, key, kind, r)
	}
}

// RefreshDeviceKeys: the key rows of a Device were rewritten by SQL: read them again.
func (d *Data) RefreshDeviceKeys(dev int64) {
	if !d.loaded {
		return
	}
	for k, v := range d.devKeys[dev] {
		delete(d.keyHolders[k][v.replaced], dev)
	}
	delete(d.devKeys, dev)
	rows, err := d.run.DB.Query("SELECT "+d.run.QKey+",kind,replaced FROM topo_identity_keys WHERE device_id="+strconv.FormatInt(dev, 10), 3)
	if err != nil {
		panic(runError{err})
	}
	for _, r := range rows {
		if _, ok := d.typ[dev]; ok {
			d.addKey(dev, r[0].S, r[1].S, int(r[2].Int()))
		}
	}
}

// ---- observations ----

func claimKey(itemid int64, ref, remote string) string {
	return strconv.FormatInt(itemid, 10) + "\x00" + ref + "\x00" + remote
}

func (d *Data) putObservation(o *ObsRow) {
	k := claimKey(o.ItemID, o.LocalPortRef, o.RemoteKey)
	d.obs[k] = o
	d.obsClaim[o.ID] = k
	if d.obsOfItem[o.ItemID] == nil {
		d.obsOfItem[o.ItemID] = map[int64]bool{}
	}
	d.obsOfItem[o.ItemID][o.ID] = true
}

// ObservationOf: the observation of a claim, or nil.
func (d *Data) ObservationOf(itemid int64, ref, remote string) *ObsRow {
	d.must()
	return d.obs[claimKey(itemid, ref, remote)]
}

// ObservationIDsOfItem: the ids of the observations of a rule, sorted.
func (d *Data) ObservationIDsOfItem(itemid int64) []int64 {
	d.must()
	var ids []int64
	for id := range d.obsOfItem[itemid] {
		ids = append(ids, id)
	}
	sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
	return ids
}

// NoteObservation: an observation was inserted or updated.
func (d *Data) NoteObservation(o *ObsRow) {
	if !d.loaded {
		return
	}
	d.putObservation(o)
}

// NoteObservationsDeleted: observations were deleted by id.
func (d *Data) NoteObservationsDeleted(ids []int64) {
	if !d.loaded {
		return
	}
	for _, id := range ids {
		if k, ok := d.obsClaim[id]; ok {
			row := d.obs[k]
			delete(d.obs, k)
			delete(d.obsClaim, id)
			if row != nil {
				delete(d.obsOfItem[row.ItemID], id)
			}
		}
	}
}
