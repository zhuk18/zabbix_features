/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package normalize

// The port of ui/include/classes/topology/CTopologyAddress.php (normalization §4.1, §4.3, §4.4; model §6.7.1).

import (
	"fmt"
	"net/netip"
	"regexp"
	"strconv"
	"strings"
)

var (
	reIPv4Strict = regexp.MustCompile(`^(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9][0-9]|[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9][0-9]|[0-9])){3}$`)
	reLLDPNum    = regexp.MustCompile(`^[0-9]{1,3}$`)
	reHex2       = regexp.MustCompile(`(?i)^[0-9a-f]{2}$`)
	// PCRE `$` without the D modifier also matches before a final newline
	reMacColon  = regexp.MustCompile(`(?i)^(?:[0-9a-f]{1,2}(?::[0-9a-f]{1,2})+|[0-9a-f]{2}(?:-[0-9a-f]{2})+)\n?$`)
	reMacDotted = regexp.MustCompile(`(?i)^[0-9a-f]{4}(\.[0-9a-f]{4})+\n?$`)
	reGroupEnd  = regexp.MustCompile(`\([^()]*\)$`)
	reDottedMac = regexp.MustCompile(`(?s)^(.*?[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4})(?:\..*)?$`)
	reDigitsDot = regexp.MustCompile(`^[0-9.]+$`)
	reWS        = regexp.MustCompile(`[ \t\n\x0B\f\r]+`)
)

// ipv4 is FILTER_VALIDATE_IP with FILTER_FLAG_IPV4: dotted decimal, no leading zero.
func ipv4(text string) bool { return reIPv4Strict.MatchString(text) }

// ipv6 is FILTER_VALIDATE_IP with FILTER_FLAG_IPV6 followed by inet_pton: the 16 bytes, or false.
func ipv6(text string) ([16]byte, bool) {
	var z [16]byte
	if ipv4(text) || strings.Contains(text, "%") || !strings.Contains(text, ":") {
		return z, false
	}
	a, err := netip.ParseAddr(text)
	if err != nil || !a.Is6() || a.Zone() != "" {
		return z, false
	}
	return a.As16(), true
}

// IPText is §4.3: IPv4 dotted decimal, IPv6 as RFC 5952 text with the groups in hex; nil when it is not an address.
func IPText(text string) *string {
	if ipv4(text) {
		return &text
	}
	b, ok := ipv6(text)
	if !ok {
		return nil
	}
	var groups [8]int
	for i := 0; i < 8; i++ {
		groups[i] = int(b[2*i])<<8 | int(b[2*i+1])
	}
	best, bestLen, run, runLen := -1, 0, -1, 0
	for i, g := range groups {
		if g == 0 {
			if run == -1 {
				run, runLen = i, 0
			}
			runLen++
			if runLen > bestLen {
				best, bestLen = run, runLen
			}
		} else {
			run = -1
		}
	}
	hex := func(list []int) string {
		parts := make([]string, len(list))
		for i, g := range list {
			parts[i] = strconv.FormatInt(int64(g), 16)
		}
		return strings.Join(parts, ":")
	}
	var s string
	if bestLen < 2 {
		s = hex(groups[:])
	} else {
		s = hex(groups[:best]) + "::" + hex(groups[best+bestLen:])
	}
	return &s
}

// Entry is one decoded address of rem_man_addrs.
type Entry struct {
	Address string
	Family  int
}

// DecodeEntries is §4.4: every usable entry of the raw rem_man_addrs, in the order of the entries.
func DecodeEntries(entries string) []Entry {
	var out []Entry
	for _, entry := range reWS.Split(PHPTrim(entries), -1) {
		if entry == "" {
			continue
		}
		var octets []int
		family := 0
		switch {
		case strings.HasPrefix(entry, "lldp:"):
			parts := strings.Split(entry[5:], ".")
			ok := true
			numbers := make([]int, len(parts))
			for i, p := range parts {
				if !reLLDPNum.MatchString(p) {
					ok = false
					break
				}
				n, _ := strconv.Atoi(p)
				if n > 255 {
					ok = false
					break
				}
				numbers[i] = n
			}
			if !ok {
				continue
			}
			family = numbers[0]
			numbers = numbers[1:]
			length := 0
			if family == 1 {
				length = 4
			} else if family == 2 {
				length = 16
			} else {
				continue
			}
			if len(numbers) == length {
				octets = numbers
			} else if len(numbers) > length && numbers[0] == len(numbers)-1 {
				octets = numbers[1 : 1+length]
				if !(family == 1 && numbers[0] == 5) && numbers[0] != length {
					continue
				}
			} else {
				continue
			}
		case strings.HasPrefix(entry, "cdp:"):
			parts := strings.Split(entry[4:], ":")
			typ := parts[0]
			parts = parts[1:]
			if typ != "1" || len(parts) != 4 {
				continue
			}
			ok := true
			for _, p := range parts {
				if !reHex2.MatchString(p) {
					ok = false
				}
			}
			if !ok {
				continue
			}
			for _, p := range parts {
				n, _ := strconv.ParseInt(p, 16, 32)
				octets = append(octets, int(n))
			}
			family = 1
		default:
			continue
		}
		if family == 1 {
			out = append(out, Entry{Address: fmt.Sprintf("%d.%d.%d.%d", octets[0], octets[1], octets[2], octets[3]), Family: 4})
		} else {
			groups := make([]string, 8)
			for i := 0; i < 8; i++ {
				groups[i] = strconv.FormatInt(int64(octets[2*i]*256+octets[2*i+1]), 16)
			}
			if t := IPText(strings.Join(groups, ":")); t != nil {
				out = append(out, Entry{Address: *t, Family: 6})
			}
		}
	}
	return out
}

// Management is §4.4 (0.11): the management address from the raw entries.
func Management(entries string) *string {
	var v4, v6, ll *string
	for _, e := range DecodeEntries(entries) {
		a := e.Address
		if IsHidden(a) {
			continue
		}
		if IsLinkLocal(a) {
			if ll == nil {
				ll = &a
			}
		} else if e.Family == 4 {
			if v4 == nil {
				v4 = &a
			}
		} else if v6 == nil {
			v6 = &a
		}
	}
	if v4 != nil {
		return v4
	}
	if v6 != nil {
		return v6
	}
	return ll
}

// packed is inet_pton, with an IPv4-mapped IPv6 address as its IPv4 bytes.
func packed(address string) []byte {
	a, err := netip.ParseAddr(address)
	if err != nil || a.Zone() != "" {
		return nil
	}
	if a.Is4() {
		b := a.As4()
		return b[:]
	}
	b := a.As16()
	if a.Is4In6() {
		return b[12:]
	}
	return b[:]
}

// IsHidden: unspecified, loopback, multicast, or not an address.
func IsHidden(address string) bool {
	p := packed(address)
	if p == nil {
		return true
	}
	if len(p) == 4 {
		return (p[0] == 0 && p[1] == 0 && p[2] == 0 && p[3] == 0) || p[0] == 0x7f || p[0]&0xf0 == 0xe0
	}
	zero, one := true, true
	for i := 0; i < 16; i++ {
		if p[i] != 0 {
			zero = false
		}
		if (i < 15 && p[i] != 0) || (i == 15 && p[i] != 1) {
			one = false
		}
	}
	return zero || one || p[0] == 0xff
}

// IsLinkLocal: 169.254.0.0/16, fe80::/10.
func IsLinkLocal(address string) bool {
	p := packed(address)
	if p == nil {
		return false
	}
	if len(p) == 4 {
		return p[0] == 0xa9 && p[1] == 0xfe
	}
	return p[0] == 0xfe && p[1]&0xc0 == 0x80
}

// CountsAsIdentity: a valid address that is not hidden and not link-local.
func CountsAsIdentity(address string) bool { return !IsHidden(address) && !IsLinkLocal(address) }

// ClaimAddresses: rem_mgmt_ip and every entry of rem_man_addrs that count for the match, without duplicates, in order.
func ClaimAddresses(attrs map[string]any) []string {
	seen := map[string]bool{}
	var order []string
	add := func(a string) {
		if !seen[a] {
			seen[a] = true
			order = append(order, a)
		}
	}
	if s, ok := attrs["rem_man_addrs"].(string); ok {
		for _, e := range DecodeEntries(s) {
			add(e.Address)
		}
	}
	if s, ok := attrs["rem_mgmt_ip"].(string); ok {
		if t := IPText(s); t != nil {
			add(*t)
		}
	}
	out := []string{}
	for _, a := range order {
		if CountsAsIdentity(a) {
			out = append(out, a)
		}
	}
	return out
}

// AddressNameKey is CTopologyAddress::nameKey (§6.7.1 "Names", 2.49, 2.56).
func AddressNameKey(name string) string {
	key := ASCIILower(PHPTrim(name))
	if without := PHPRtrim(reGroupEnd.ReplaceAllString(key, "")); without != "" {
		key = without
	}
	if m := reDottedMac.FindStringSubmatch(key); m != nil {
		return m[1]
	}
	if key != "" && !reDigitsDot.MatchString(key) {
		if dot := strings.Index(key, "."); dot > 0 {
			key = key[:dot]
		}
	}
	return key
}

// ScopePorts: the reporter Ports of a Device without a chassis (scope_ports, and the old scope_port), sorted, distinct.
func ScopePorts(attrs map[string]any) []int64 {
	set := map[int64]bool{}
	if list, ok := attrs["scope_ports"].([]any); ok {
		for _, v := range list {
			set[PHPInt(v)] = true
		}
	}
	if v, ok := attrs["scope_port"]; ok && v != nil {
		set[PHPInt(v)] = true
	}
	out := make([]int64, 0, len(set))
	for v := range set {
		out = append(out, v)
	}
	sortInt64(out)
	return out
}

func sortInt64(a []int64) {
	for i := 1; i < len(a); i++ {
		for j := i; j > 0 && a[j-1] > a[j]; j-- {
			a[j-1], a[j] = a[j], a[j-1]
		}
	}
}

// MacOctets is §4.1: the octets of a value that is shaped like a MAC, or nil (text).
func MacOctets(value string) []string {
	if reMacColon.MatchString(value) {
		return regexp.MustCompile(`[:-]`).Split(value, -1)
	}
	if reMacDotted.MatchString(value) {
		v := strings.ReplaceAll(value, ".", "")
		var out []string
		for i := 0; i < len(v); i += 2 {
			end := i + 2
			if end > len(v) {
				end = len(v)
			}
			out = append(out, v[i:end])
		}
		return out
	}
	return nil
}

// MacFormID: a value in MAC form that is not a placeholder, as the normal MAC; else nil.
func MacFormID(text string) *string {
	o := MacOctets(PHPTrim(text))
	if o == nil || len(o) != 6 {
		return nil
	}
	m := normalMac(o)
	if m == "00:00:00:00:00:00" || m == "ff:ff:ff:ff:ff:ff" {
		return nil
	}
	return &m
}

func normalMac(octets []string) string {
	parts := make([]string, len(octets))
	for i, o := range octets {
		if len(o) < 2 {
			o = strings.Repeat("0", 2-len(o)) + o
		}
		parts[i] = ASCIILower(o)
	}
	return strings.Join(parts, ":")
}

// ClaimSide is one side of ClaimsMatch: the addresses that can match, the name, the chassis id as text.
type ClaimSide struct {
	Addrs   []string
	Name    string
	Chassis string
}

// ClaimsMatch is the match predicate of model §6.7.1 ("Match", "names differ").
func ClaimsMatch(a, b ClaimSide) bool {
	for _, p := range [][2]ClaimSide{{a, b}, {b, a}} {
		text := PHPTrim(p[0].Name)
		if text != "" && PHPTrim(p[1].Chassis) != "" && asciiOnlyFold(text, PHPTrim(p[1].Chassis)) {
			return true
		}
	}
	ka, kb := AddressNameKey(a.Name), AddressNameKey(b.Name)
	differ := ka != "" && kb != "" && ka != kb
	equal := ka != "" && ka == kb
	common := false
	for _, x := range a.Addrs {
		for _, y := range b.Addrs {
			if x == y {
				common = true
			}
		}
	}
	return (equal || common) && !differ
}

// strcasecmp compares bytes with ASCII case folding only
func asciiOnlyFold(a, b string) bool { return ASCIILower(a) == ASCIILower(b) }
