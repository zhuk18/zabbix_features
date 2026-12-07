/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

// The port of topology_freshness.inc.php: the freshness threshold, the limit of neighbors on a port, the allowed age of a snapshot.

import (
	"html"
	"regexp"
	"strconv"
	"strings"

	"golang.zabbix.com/agent2/pkg/topology/normalize"
)

const (
	FreshMacro           = "{$TOPOLOGY.LINK.FRESH.SECONDS}"
	FreshDefault         = 604800
	FreshMin             = 60
	PortNeighborsMacro   = "{$TOPOLOGY.PORT.NEIGHBORS.MAX}"
	PortNeighborsDefault = 32
	PortNeighborsMin     = 1
	AgeIntervals         = 3
	AgeMin               = 600
)

var (
	reDigits    = regexp.MustCompile(`^[0-9]+$`)
	reDigits19  = regexp.MustCompile(`^[0-9]{1,9}$`)
	reInterval  = regexp.MustCompile(`^([0-9]{1,9})([smhdw]?)$`)
	reUserMacro = regexp.MustCompile(`\{\$[A-Z0-9_.]+\}`)
)

func phpHTML(s string) string {
	// htmlspecialchars(ENT_QUOTES): & " ' < >
	return strings.ReplaceAll(html.EscapeString(s), "&#34;", "&quot;")
}

// FreshSecondsOf is topology_fresh_seconds: [seconds, warning].
func FreshSecondsOf(raw *string) (int64, *string) {
	if raw == nil {
		return FreshDefault, nil
	}
	if reDigits.MatchString(*raw) {
		if n := normalize.PHPStringToInt(*raw); n >= FreshMin {
			return n, nil
		}
	}
	w := "Macro " + FreshMacro + " has the value \"" + phpHTML(*raw) + "\", which is not a number of seconds of at least " + strconv.Itoa(FreshMin) +
		"; the default " + strconv.Itoa(FreshDefault) + " is used."
	return FreshDefault, &w
}

// PortNeighborsMaxOf is topology_port_neighbors_max: [limit, warning].
func PortNeighborsMaxOf(raw *string) (int64, *string) {
	if raw == nil {
		return PortNeighborsDefault, nil
	}
	if reDigits19.MatchString(*raw) {
		if n := normalize.PHPStringToInt(*raw); n >= PortNeighborsMin {
			return n, nil
		}
	}
	w := "Macro " + PortNeighborsMacro + " has the value \"" + phpHTML(*raw) + "\", which is not a number of at least " + strconv.Itoa(PortNeighborsMin) +
		"; the default " + strconv.Itoa(PortNeighborsDefault) + " is used."
	return PortNeighborsDefault, &w
}

// IntervalSeconds is topology_interval_seconds: the simple update interval in seconds, nil when there is no base.
func IntervalSeconds(text *string) *int64 {
	if text == nil {
		return nil
	}
	simple := strings.SplitN(normalize.PHPTrim(*text), ";", 2)[0]
	m := reInterval.FindStringSubmatch(simple)
	if m == nil {
		return nil
	}
	mult := map[string]int64{"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[m[2]]
	s := normalize.PHPStringToInt(m[1]) * mult
	if s > 0 {
		return &s
	}
	return nil
}

// AllowedAgeOf is topology_allowed_age.
func AllowedAgeOf(base *int64, threshold int64) int64 {
	if base == nil {
		return threshold
	}
	a := AgeIntervals * *base
	if a < AgeMin {
		a = AgeMin
	}
	if a > threshold {
		return threshold
	}
	return a
}

// RuleBase is topology_rule_base over the run's connection.
func (r *Run) RuleBase(itemid int64) *int64 {
	one := func(sql string, n int) []fieldRow {
		rows, err := r.DB.Query(sql, n)
		if err != nil || len(rows) == 0 {
			return nil
		}
		out := make([]fieldRow, n)
		for i, f := range rows[0] {
			out[i] = fieldRow{S: f.S, Valid: f.Valid}
		}
		return out
	}
	resolve := func(text string, hostid int64) string {
		if !strings.Contains(text, "{$") {
			return text
		}
		macros := map[string]string{}
		take := func(sql string) {
			rows, err := r.DB.Query(sql, 2)
			if err != nil {
				return
			}
			for _, row := range rows {
				if _, ok := macros[row[0].S]; !ok {
					macros[row[0].S] = row[1].S
				}
			}
		}
		level := []int64{hostid}
		seen := map[int64]bool{hostid: true}
		for depth := 0; len(level) > 0 && depth < 20; depth++ {
			var next []int64
			for _, id := range level {
				take("SELECT macro,value FROM hostmacro WHERE hostid=" + i64(id) + " AND type=0")
				rows, _ := r.DB.Query("SELECT templateid FROM hosts_templates WHERE hostid="+i64(id), 1)
				for _, l := range rows {
					t := l[0].Int()
					if !seen[t] {
						seen[t] = true
						next = append(next, t)
					}
				}
			}
			level = next
		}
		take("SELECT macro,value FROM globalmacro WHERE type=0")
		return reUserMacro.ReplaceAllStringFunc(text, func(m string) string {
			if v, ok := macros[m]; ok {
				return v
			}
			return m
		})
	}
	rule := one("SELECT itemid,hostid,type,delay,master_itemid FROM items WHERE itemid="+i64(itemid), 5)
	if rule == nil {
		return nil
	}
	hostid := rule[1].Int()
	master := rule
	for depth := 0; master[2].Int() == 18 && master[4].Valid && depth < 20; depth++ {
		if master = one("SELECT itemid,hostid,type,delay,master_itemid FROM items WHERE itemid="+i64(master[4].Int()), 5); master == nil {
			return nil
		}
	}
	if master[2].Int() == 18 {
		return nil
	}
	for _, id := range []int64{rule[0].Int(), master[0].Int()} {
		if beat := one("SELECT params FROM item_preproc WHERE itemid="+i64(id)+" AND type=20 ORDER BY step LIMIT 1", 1); beat != nil {
			s := resolve(beat[0].S, hostid)
			return IntervalSeconds(&s)
		}
	}
	if master[2].Int() == 2 {
		return nil
	}
	s := resolve(master[3].S, hostid)
	return IntervalSeconds(&s)
}
