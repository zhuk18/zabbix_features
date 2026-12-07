/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

// The port of ui/include/classes/topology/CTopologyDecisionRules.php: operator decisions as records (model §6.7.8).

import (
	"regexp"
	"sort"
	"strings"

	"golang.zabbix.com/agent2/pkg/topology/normalize"
)

const (
	KindMerge         = "merge"
	KindNotSame       = "not_same"
	KindAcceptChassis = "accept_chassis"
	KindAssociate     = "associate"
	NormVersion       = 1
)

// Record is a row of topo_decision.
type Record struct {
	DecisionID int64
	Kind       string
	KeyA       string
	KeyB       *string
	KeysB      *string // JSON text
	HostID     *int64
	ProxyID    *int64
}

// ScopePortRef is a reporter port where a Device was seen.
type ScopePortRef struct {
	HostID int64
	Name   string
}

// NaturalKey: the strongest identity key, else `port:<hostid>:<port name key>:<name key>`; nil when there is nothing to name it by.
func NaturalKey(keys []string, attrs Map, ports []ScopePortRef) *string {
	type rk struct {
		rank int
		key  string
	}
	var ranked []rk
	for _, k := range keys {
		switch {
		case strings.HasPrefix(k, "chassis:mac:"):
			ranked = append(ranked, rk{0, k})
		case strings.HasPrefix(k, "chassis:"):
			ranked = append(ranked, rk{1, k})
		case strings.HasPrefix(k, "cdp:"):
			ranked = append(ranked, rk{2, k})
		case strings.HasPrefix(k, "manual:"):
			ranked = append(ranked, rk{3, k})
		}
	}
	if len(ranked) > 0 {
		sort.Slice(ranked, func(i, j int) bool {
			if ranked[i].rank != ranked[j].rank {
				return ranked[i].rank < ranked[j].rank
			}
			return ranked[i].key < ranked[j].key
		})
		return &ranked[0].key
	}
	nameKey := normalize.AddressNameKey(Str(attrs["sysname"]))
	var cands []string
	for _, p := range ports {
		if pk := normalize.AddressNameKey(p.Name); pk != "" {
			cands = append(cands, "port:"+i64(p.HostID)+":"+pk+":"+nameKey)
		}
	}
	if len(cands) == 0 || nameKey == "" {
		return nil
	}
	sort.Strings(cands)
	return &cands[0]
}

var reChassisScoped = regexp.MustCompile(`(?s)^chassis:[^:]+:(?:server|pg:\d+|proxy:\d+):(.*)$`)

// ChassisOfKey: the chassis value of a chassis key string; nil for another kind.
func ChassisOfKey(key string) *string {
	if strings.HasPrefix(key, "chassis:mac:") {
		v := key[len("chassis:mac:"):]
		return &v
	}
	if m := reChassisScoped.FindStringSubmatch(key); m != nil {
		return &m[1]
	}
	return nil
}

// IsPortKey: a `port:` key.
func IsPortKey(key string) bool { return strings.HasPrefix(key, "port:") }

// RecordKeys: the keys of one side of a record ("a": key_a; "b": key_b and keys_b), unique, in order.
func RecordKeys(rec *Record, side string) []string {
	if side == "a" {
		return []string{rec.KeyA}
	}
	var keys []string
	seen := map[string]bool{}
	add := func(k string) {
		if !seen[k] {
			seen[k] = true
			keys = append(keys, k)
		}
	}
	if rec.KeyB != nil {
		add(*rec.KeyB)
	}
	if rec.KeysB != nil && *rec.KeysB != "" {
		if list, ok := Decode(*rec.KeysB).([]any); ok {
			for _, k := range list {
				if s, ok := k.(string); ok && s != "" {
					add(s)
				}
			}
		}
	}
	return keys
}

// MergeClasses is the result of mergeClasses.
type MergeClasses struct {
	ClassOf   map[string]int
	Keys      map[int][]string
	Conflicts [][2]int64 // [merge decisionid, not_same decisionid]
}

// ComputeMergeClasses: the merge classes of the records (merges chain; a not_same pair between two classes refuses the merge).
func ComputeMergeClasses(records []*Record) *MergeClasses {
	mc := &MergeClasses{ClassOf: map[string]int{}, Keys: map[int][]string{}}
	next := 0
	var notSame []*Record
	for _, r := range records {
		if r.Kind == KindNotSame {
			notSame = append(notSame, r)
		}
	}
	classFor := func(k string) int {
		if c, ok := mc.ClassOf[k]; ok {
			return c
		}
		mc.ClassOf[k] = next
		mc.Keys[next] = []string{k}
		next++
		return next - 1
	}
	for _, rec := range records {
		if rec.Kind != KindMerge {
			continue
		}
		a := classFor(rec.KeyA)
		bKeys := RecordKeys(rec, "b")
		if len(bKeys) == 0 {
			continue
		}
		target := a
		var join []int
		for _, k := range bKeys {
			c := classFor(k)
			if c != target && !containsInt(join, c) {
				join = append(join, c)
			}
		}
		var refused *int64
	outer:
		for _, c := range join {
			for _, pair := range notSame {
				x, okx := mc.ClassOf[pair.KeyA]
				y, oky := -1, false
				if pair.KeyB != nil {
					y, oky = mc.ClassOf[*pair.KeyB]
				}
				if okx && oky && ((x == target && y == c) || (x == c && y == target)) {
					id := pair.DecisionID
					refused = &id
					break outer
				}
			}
		}
		if refused != nil {
			mc.Conflicts = append(mc.Conflicts, [2]int64{rec.DecisionID, *refused})
			continue
		}
		for _, c := range join {
			for _, k := range mc.Keys[c] {
				mc.ClassOf[k] = target
				mc.Keys[target] = append(mc.Keys[target], k)
			}
			delete(mc.Keys, c)
		}
	}
	for c, list := range mc.Keys {
		seen := map[string]bool{}
		var u []string
		for _, k := range list {
			if !seen[k] {
				seen[k] = true
				u = append(u, k)
			}
		}
		mc.Keys[c] = u
	}
	return mc
}

func containsInt(list []int, v int) bool {
	for _, x := range list {
		if x == v {
			return true
		}
	}
	return false
}

// NotSamePairs: the pairs that a not_same record names, as the keys of the two classes.
func NotSamePairs(records []*Record, mc *MergeClasses) [][2][]string {
	var pairs [][2][]string
	for _, rec := range records {
		if rec.Kind != KindNotSame || rec.KeyB == nil {
			continue
		}
		side := func(k string) []string {
			if c, ok := mc.ClassOf[k]; ok {
				return mc.Keys[c]
			}
			return []string{k}
		}
		pairs = append(pairs, [2][]string{side(rec.KeyA), side(*rec.KeyB)})
	}
	return pairs
}
