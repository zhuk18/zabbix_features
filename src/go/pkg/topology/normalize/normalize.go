/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

// Package normalize is the step Normalize of the reconciliation (model §6.0, §6.3; normalization §3-§5): the port of
// database/topology/discovery/ingest/TopologyNormalize.php and ui/include/classes/topology/CTopologyAddress.php. Pure
// functions, no database; normalization_cases.json is their test, as for the PHP.
package normalize

import (
	"encoding/hex"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"
)

const white = " \t\n\x0B\f\r"

var quotes = [][2]string{{`"`, `"`}, {"'", "'"}, {"“", "”"}}

var (
	reMacLike   = regexp.MustCompile(`(?i)^([0-9a-f]{2}:){5}[0-9a-f]{2}\n?$`)
	reControl   = regexp.MustCompile(`[\x00-\x08\x0A-\x1F\x7F]`)
	reSEP       = regexp.MustCompile(`(?i)^(?:SEP)?([0-9a-f]{12})$`)
	reNumeric   = regexp.MustCompile(`^[0-9]{1,10}$`)
	rePortMac   = regexp.MustCompile(`^([0-9a-f]{2}:){5}[0-9a-f]{2}$`)
	defaultRegs = map[string]*regexp.Regexp{}
)

// MacLike: shaped like the normal form 00:1a:2b:3c:4d:5e, any case.
func MacLike(v string) bool { return reMacLike.MatchString(v) }

// IsPlaceholderMac: 00:00:00:00:00:00 and ff:ff:ff:ff:ff:ff, any case.
func IsPlaceholderMac(mac *string) bool {
	if mac == nil {
		return false
	}
	m := ASCIILower(*mac)
	return m == "00:00:00:00:00:00" || m == "ff:ff:ff:ff:ff:ff"
}

// TextOrHex is §3: trailing NUL bytes removed; valid UTF-8 without a control character other than tab is text, else the hex form of all the bytes.
func TextOrHex(raw string) string {
	text := strings.TrimRight(raw, "\x00")
	if text == "" {
		return ""
	}
	if !utf8.ValidString(text) || reControl.MatchString(text) || hasC1(text) {
		h := hex.EncodeToString([]byte(raw))
		parts := make([]string, 0, len(h)/2)
		for i := 0; i < len(h); i += 2 {
			parts = append(parts, h[i:i+2])
		}
		return strings.Join(parts, ":")
	}
	return text
}

// hasC1: the UTF-8 form of U+0080..U+009F (\xC2[\x80-\x9F]).
func hasC1(s string) bool {
	for i := 0; i+1 < len(s); i++ {
		if s[i] == 0xC2 && s[i+1] >= 0x80 && s[i+1] <= 0x9F {
			return true
		}
	}
	return false
}

// Clean is §4.5 steps 2-4 repeated (step 5): NUL, white space, one pair of quotes, white space; nil = no value.
func Clean(value string) *string {
	if value == "" {
		return nil
	}
	if !strings.ContainsAny(value[:1], " \t\n\x0B\f\r\"'\xE2") && !strings.ContainsAny(value[len(value)-1:], " \t\n\x0B\f\r\"'\x00\x9D") {
		return &value
	}
	for {
		before := value
		value = strings.Trim(strings.TrimRight(value, "\x00"), white)
		for _, q := range quotes {
			if len(value) >= len(q[0])+len(q[1]) && strings.HasPrefix(value, q[0]) && strings.HasSuffix(value, q[1]) {
				value = strings.Trim(value[len(q[0]):len(value)-len(q[1])], white)
				break
			}
		}
		if value == before {
			break
		}
	}
	if value == "" {
		return nil
	}
	return &value
}

// NameKey is §4.6 (the port name key): clean, ASCII lower case, no white space between the leading letters and the first digit, a long form replaced by its short form.
func NameKey(value string) *string {
	k := Clean(value)
	if k == nil {
		return nil
	}
	key := ASCIILower(*k)
	// ^([a-z-]+)[ws]+(?=[0-9])
	i := 0
	for i < len(key) && ((key[i] >= 'a' && key[i] <= 'z') || key[i] == '-') {
		i++
	}
	if i > 0 {
		j := i
		for j < len(key) && strings.IndexByte(white, key[j]) >= 0 {
			j++
		}
		if j > i && j < len(key) && key[j] >= '0' && key[j] <= '9' {
			key = key[:i] + key[j:]
		}
	}
	for _, f := range PortNameForms {
		if strings.HasPrefix(key, f[0]) && len(key) > len(f[0]) && key[len(f[0])] >= '0' && key[len(f[0])] <= '9' {
			s := f[1] + key[len(f[0]):]
			return &s
		}
	}
	return &key
}

// CDPDeviceID is §4.9, §4.10: ["mac", mac] / ["none"] / ["name", text] / ["key", key].
func CDPDeviceID(value string) []string {
	t := Clean(value)
	if t == nil {
		return []string{"none"}
	}
	text := *t
	var mac []string
	if o := MacOctets(text); o != nil && len(o) == 6 {
		mac = o
	} else if m := reSEP.FindStringSubmatch(text); m != nil {
		for i := 0; i < 12; i += 2 {
			mac = append(mac, m[1][i:i+2])
		}
	}
	if mac != nil {
		n := normalMac(mac)
		if n == "00:00:00:00:00:00" || n == "ff:ff:ff:ff:ff:ff" {
			return []string{"none"}
		}
		return []string{"mac", n}
	}
	key := AddressNameKey(text)
	if key == "" {
		return []string{"none"}
	}
	for _, d := range DefaultNames {
		if d[0] == "exact" {
			if key == d[1] {
				return []string{"name", text}
			}
		} else {
			re, ok := defaultRegs[d[1]]
			if !ok {
				re = regexp.MustCompile(`^(?:` + d[1] + `)$`)
				defaultRegs[d[1]] = re
			}
			if re.MatchString(key) {
				return []string{"name", text}
			}
		}
	}
	return []string{"key", key}
}

// NumericID is §4.7: 1 to 10 ASCII digits after cleaning, 1..2147483647; else nil.
func NumericID(value string) *int64 {
	v := Clean(value)
	if v == nil || !reNumeric.MatchString(*v) {
		return nil
	}
	n, _ := strconv.ParseInt(*v, 10, 64)
	if n > 0 && n <= 2147483647 {
		return &n
	}
	return nil
}

// LocalPortRef is model §6.7.6, §7.1: ifindex:<n>, num:<n>, name:<if_name>, cut at 64 bytes.
func LocalPortRef(row map[string]any) string {
	if v, ok := row["if_index"]; ok && v != nil && PHPString(v) != "" {
		s := PHPString(v)
		if n := NumericID(s); n != nil {
			return "ifindex:" + strconv.FormatInt(*n, 10)
		}
		if c := Clean(s); c != nil {
			return "ifindex:" + *c
		}
		return "ifindex:"
	}
	num := PHPString(row["loc_port_num"])
	if num == "" {
		if name := Clean(PHPString(row["if_name"])); name != nil {
			return cut("name:"+*name, 64)
		}
	}
	if n := NumericID(num); n != nil {
		return cut("num:"+strconv.FormatInt(*n, 10), 64)
	}
	if c := Clean(num); c != nil {
		return cut("num:"+*c, 64)
	}
	return "num:"
}

func cut(s string, n int) string {
	if len(s) > n {
		return s[:n]
	}
	return s
}

// PortMac is §4.8: the 0-based index of the one port that has this MAC; -1 when none or several or the MAC is not usable.
func PortMac(mac string, portMacs []*string) int {
	if !rePortMac.MatchString(mac) || IsPlaceholderMac(&mac) {
		return -1
	}
	hit := -1
	for i, m := range portMacs {
		if m != nil && *m == mac {
			if hit >= 0 {
				return -1
			}
			hit = i
		}
	}
	return hit
}

// macField is the $mac closure of TopologyNormalize::row: the value is not MAC-shaped: unchanged; the wrong length: nil when strict, else unchanged.
func macField(value string, strict bool) *string {
	o := MacOctets(value)
	if o == nil {
		return &value
	}
	if len(o) != 6 {
		if strict {
			return nil
		}
		return &value
	}
	n := normalMac(o)
	return &n
}

// Row is TopologyNormalize::row: the identity normalization of one NEIGHBORS/PORTS row. The row is changed in place
// and returned; a skipped row gives nil and the reason.
func Row(row map[string]any) (map[string]any, string) {
	str := func(k string) (string, bool) {
		s, ok := row[k].(string)
		return s, ok
	}
	for _, f := range []string{"loc_chassis", "mac", "rem_chassis", "rem_port", "rem_mgmt_ip", "rem_chassis_type", "rem_port_type"} {
		if s, ok := str(f); ok {
			row[f] = strings.TrimRight(s, "\x00 ")
		}
	}
	for _, f := range []string{"name", "descr", "if_name", "rem_sysname", "rem_port_desc", "loc_port_desc", "loc_sysname"} {
		if s, ok := str(f); ok {
			if c := Clean(s); c == nil {
				delete(row, f)
			} else {
				row[f] = *c
			}
		}
	}
	for _, f := range []struct {
		name   string
		strict bool
	}{{"loc_chassis", false}, {"mac", true}} {
		if Isset(row, f.name) && PHPString(row[f.name]) != "" {
			v := macField(PHPString(row[f.name]), f.strict)
			if v == nil {
				return nil, f.name + ": a MAC of the wrong length"
			}
			row[f.name] = *v
		}
	}
	if Isset(row, "loc_chassis") {
		lc := PHPString(row["loc_chassis"])
		if IsPlaceholderMac(&lc) {
			delete(row, "loc_chassis")
		}
	}
	for _, p := range [][2]string{{"rem_chassis", "rem_chassis_type"}, {"rem_port", "rem_port_type"}} {
		field, typeField := p[0], p[1]
		if !Isset(row, field) || PHPString(row[field]) == "" {
			continue
		}
		value := PHPString(row[field])
		typ := PHPString(row[typeField])
		switch {
		case typ == "macAddress" && field == "rem_chassis":
			if o := MacOctets(value); o != nil && len(o) != 6 {
				row["chassis_invalid"] = true
			} else {
				row[field] = *macField(value, true)
			}
		case typ == "macAddress":
			v := macField(value, true)
			if v == nil {
				return nil, field + ": a MAC of the wrong length"
			}
			row[field] = *v
		case typ == "networkAddress":
			if n := IPText(value); n != nil {
				row[field] = *n
			}
		default:
			if c := Clean(value); c == nil {
				delete(row, field)
			} else {
				row[field] = *c
			}
		}
	}
	source := "lldp"
	if Isset(row, "source") {
		source = PHPString(row["source"])
	}
	if source == "cdp" && PHPString(row["rem_chassis"]) == "" && Isset(row, "rem_sysname") {
		id := CDPDeviceID(PHPString(row["rem_sysname"]))
		switch id[0] {
		case "mac":
			row["rem_chassis"] = id[1]
			row["rem_chassis_type"] = "macAddress"
			delete(row, "rem_sysname")
		case "none":
			delete(row, "rem_sysname")
		}
	}
	if s, ok := str("loc_port_id"); ok {
		var cleaned *string
		if PHPString(row["loc_port_id_type"]) == "macAddress" {
			if v := macField(s, false); v != nil {
				cleaned = v
			} else {
				cleaned = &s
			}
		} else {
			cleaned = Clean(s)
		}
		if cleaned == nil || *cleaned == "" {
			delete(row, "loc_port_id")
		} else {
			row["loc_port_id"] = *cleaned
		}
	}
	if Isset(row, "rem_mgmt_ip") && PHPString(row["rem_mgmt_ip"]) != "" {
		ip := IPText(PHPString(row["rem_mgmt_ip"]))
		if ip == nil {
			return nil, "rem_mgmt_ip: not an IP address"
		}
		row["rem_mgmt_ip"] = *ip
	} else if s, ok := str("rem_man_addrs"); ok {
		if a := Management(s); a != nil {
			row["rem_mgmt_ip"] = *a
		}
	}
	if Isset(row, "rem_man_addrs") {
		if _, ok := str("rem_man_addrs"); !ok {
			delete(row, "rem_man_addrs")
		}
	}
	return row, ""
}
