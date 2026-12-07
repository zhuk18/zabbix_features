/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

// JSON as PHP writes and reads it: json_decode($text, true) keeps integers and floats apart (here: json.Number keeps
// the text), json_encode writes an empty array as [] (an empty map here too), a float with ".0" when it is integral,
// "/" as "\/", and every non-ASCII character as \uXXXX. Stored in a JSON column the escapes do not matter; the number
// forms and [] against {} do.

import (
	"bytes"
	"encoding/json"
	"math"
	"sort"
	"strconv"
	"strings"
	"unicode/utf8"

	"golang.zabbix.com/agent2/pkg/topology/normalize"
)

// Map is a PHP array with string keys, as decoded from JSON. The order of the keys is kept in Keys when it matters
// (the summary); for attributes stored in a JSON column it does not.
type Map = map[string]any

// Decode is json_decode($text, true): nil for "" or invalid text ("?: []" of the callers gives an empty map).
func Decode(text string) any {
	if text == "" {
		return nil
	}
	d := json.NewDecoder(strings.NewReader(text))
	d.UseNumber()
	var v any
	if err := d.Decode(&v); err != nil {
		return nil
	}
	return v
}

// DecodeMap is `json_decode($text, true) ?: []` for attributes: always a map (a JSON list or scalar gives an empty map, as the callers use it).
func DecodeMap(text string) Map {
	if m, ok := Decode(text).(map[string]any); ok {
		return m
	}
	return Map{}
}

// Encode is json_encode($value) for the values of the run.
func Encode(v any) string {
	var b bytes.Buffer
	encode(&b, v)
	return b.String()
}

func encode(b *bytes.Buffer, v any) {
	switch t := v.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		if t {
			b.WriteString("true")
		} else {
			b.WriteString("false")
		}
	case string:
		encodeString(b, t)
	case json.Number:
		b.WriteString(string(t))
	case int:
		b.WriteString(strconv.Itoa(t))
	case int64:
		b.WriteString(strconv.FormatInt(t, 10))
	case float64:
		b.WriteString(phpJSONFloat(t))
	case []any:
		b.WriteByte('[')
		for i, x := range t {
			if i > 0 {
				b.WriteByte(',')
			}
			encode(b, x)
		}
		b.WriteByte(']')
	case []string:
		b.WriteByte('[')
		for i, x := range t {
			if i > 0 {
				b.WriteByte(',')
			}
			encodeString(b, x)
		}
		b.WriteByte(']')
	case []int64:
		b.WriteByte('[')
		for i, x := range t {
			if i > 0 {
				b.WriteByte(',')
			}
			b.WriteString(strconv.FormatInt(x, 10))
		}
		b.WriteByte(']')
	case *OMap:
		t.encode(b)
	case map[string]any:
		if len(t) == 0 {
			b.WriteString("[]")
			return
		}
		keys := make([]string, 0, len(t))
		for k := range t {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		b.WriteByte('{')
		for i, k := range keys {
			if i > 0 {
				b.WriteByte(',')
			}
			encodeString(b, k)
			b.WriteByte(':')
			encode(b, t[k])
		}
		b.WriteByte('}')
	default:
		j, _ := json.Marshal(t)
		b.Write(j)
	}
}

// phpJSONFloat: json_encode of a float with serialize_precision -1.
func phpJSONFloat(f float64) string {
	if math.IsInf(f, 0) || math.IsNaN(f) {
		return "0"
	}
	if f == math.Trunc(f) && math.Abs(f) < 1e15 {
		return strconv.FormatFloat(f, 'f', -1, 64) + ".0"
	}
	s := strconv.FormatFloat(f, 'g', -1, 64)
	if strings.Contains(s, "e") {
		mant, exp, _ := strings.Cut(s, "e")
		if !strings.Contains(mant, ".") {
			mant += ".0"
		}
		sign := "+"
		if strings.HasPrefix(exp, "-") {
			sign = "-"
		}
		exp = strings.TrimLeft(strings.TrimLeft(exp, "+-"), "0")
		return mant + "e" + sign + exp
	}
	return s
}

func encodeString(b *bytes.Buffer, s string) {
	b.WriteByte('"')
	for i := 0; i < len(s); {
		r, size := utf8.DecodeRuneInString(s[i:])
		switch {
		case r == '"':
			b.WriteString(`\"`)
		case r == '\\':
			b.WriteString(`\\`)
		case r == '/':
			b.WriteString(`\/`)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case r == '\b':
			b.WriteString(`\b`)
		case r == '\f':
			b.WriteString(`\f`)
		case r < 0x20:
			b.WriteString(`\u00`)
			b.WriteString(strconv.FormatInt(int64(r)>>4, 16))
			b.WriteString(strconv.FormatInt(int64(r)&15, 16))
		case r == utf8.RuneError && size == 1:
			b.WriteString(`�`) // JSON_INVALID_UTF8_SUBSTITUTE of the callers that set it; the others fail in PHP
		case r < 0x80:
			b.WriteRune(r)
		case r <= 0xFFFF:
			b.WriteString(`\u` + leftPad4(strconv.FormatInt(int64(r), 16)))
		default:
			r -= 0x10000
			b.WriteString(`\u` + leftPad4(strconv.FormatInt(int64(0xD800+(r>>10)), 16)))
			b.WriteString(`\u` + leftPad4(strconv.FormatInt(int64(0xDC00+(r&0x3FF)), 16)))
		}
		i += size
	}
	b.WriteByte('"')
}

func leftPad4(s string) string {
	for len(s) < 4 {
		s = "0" + s
	}
	return s
}

// OMap is a PHP array whose key order matters (the summary, the status): keys in insertion order.
type OMap struct {
	Keys []string
	Vals map[string]any
}

// NewOMap makes an empty ordered map.
func NewOMap() *OMap { return &OMap{Vals: map[string]any{}} }

// Set sets a key (a new key goes to the end, as in PHP).
func (m *OMap) Set(k string, v any) {
	if _, ok := m.Vals[k]; !ok {
		m.Keys = append(m.Keys, k)
	}
	m.Vals[k] = v
}

// Get gives the value of a key.
func (m *OMap) Get(k string) any { return m.Vals[k] }

func (m *OMap) encode(b *bytes.Buffer) {
	if len(m.Keys) == 0 {
		b.WriteString("[]")
		return
	}
	b.WriteByte('{')
	for i, k := range m.Keys {
		if i > 0 {
			b.WriteByte(',')
		}
		encodeString(b, k)
		b.WriteByte(':')
		encode(b, m.Vals[k])
	}
	b.WriteByte('}')
}

// Int is (int) of a decoded JSON value (json.Number too).
func Int(v any) int64 {
	if n, ok := v.(json.Number); ok {
		if i, err := n.Int64(); err == nil {
			return i
		}
		f, _ := n.Float64()
		return int64(f)
	}
	return normalize.PHPInt(v)
}

// Str is (string) of a decoded JSON value (json.Number too).
func Str(v any) string {
	if n, ok := v.(json.Number); ok {
		if _, err := n.Int64(); err == nil {
			return string(n)
		}
		f, _ := n.Float64()
		return normalize.PHPFloatString(f)
	}
	return normalize.PHPString(v)
}

// IsInt is is_int() of a decoded JSON value.
func IsInt(v any) bool {
	switch t := v.(type) {
	case json.Number:
		_, err := t.Int64()
		return err == nil && !strings.ContainsAny(string(t), ".eE")
	case int, int64:
		return true
	}
	return false
}
