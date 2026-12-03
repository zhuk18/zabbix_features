/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package normalize

import (
	"math"
	"strconv"
	"strings"
)

// The PHP functions that the rules use, with their exact semantics.

const phpTrimChars = " \t\n\r\x00\x0B" // trim(), rtrim() without a character list

// PHPTrim is trim() with the default characters.
func PHPTrim(s string) string { return strings.Trim(s, phpTrimChars) }

// PHPRtrim is rtrim() with the default characters.
func PHPRtrim(s string) string { return strings.TrimRight(s, phpTrimChars) }

// ASCIILower is strtolower() of PHP 8.2+ (ASCII only).
func ASCIILower(s string) string {
	b := []byte(s)
	changed := false
	for i, c := range b {
		if c >= 'A' && c <= 'Z' {
			b[i] = c + 32
			changed = true
		}
	}
	if !changed {
		return s
	}
	return string(b)
}

// ASCIIUpper is strtoupper() of PHP 8.2+ (ASCII only).
func ASCIIUpper(s string) string {
	b := []byte(s)
	for i, c := range b {
		if c >= 'a' && c <= 'z' {
			b[i] = c - 32
		}
	}
	return string(b)
}

// PHPString is (string) $value of a value decoded from JSON (string, float64 for a number, bool, nil).
func PHPString(v any) string {
	switch t := v.(type) {
	case nil:
		return ""
	case string:
		return t
	case bool:
		if t {
			return "1"
		}
		return ""
	case int:
		return strconv.Itoa(t)
	case int64:
		return strconv.FormatInt(t, 10)
	case float64:
		return PHPFloatString(t)
	}
	return ""
}

// PHPFloatString is (string) of a float with serialize_precision -1 (the shortest form; an integral float has no ".0").
func PHPFloatString(f float64) string {
	if math.IsInf(f, 1) {
		return "INF"
	}
	if math.IsInf(f, -1) {
		return "-INF"
	}
	if math.IsNaN(f) {
		return "NAN"
	}
	if f == math.Trunc(f) && math.Abs(f) < 1e15 {
		return strconv.FormatFloat(f, 'f', -1, 64)
	}
	s := strconv.FormatFloat(f, 'G', -1, 64)
	if strings.Contains(s, "E") {
		// PHP: 1.0E+25
		mant, exp, _ := strings.Cut(s, "E")
		if !strings.Contains(mant, ".") {
			mant += ".0"
		}
		if !strings.HasPrefix(exp, "-") && !strings.HasPrefix(exp, "+") {
			exp = "+" + exp
		}
		exp = strings.TrimLeft(exp[1:], "0")
		return mant + "E" + string(s[strings.Index(s, "E")+1]) + exp
	}
	return s
}

// PHPInt is (int) of a value decoded from JSON.
func PHPInt(v any) int64 {
	switch t := v.(type) {
	case nil:
		return 0
	case bool:
		if t {
			return 1
		}
		return 0
	case float64:
		return int64(t)
	case int:
		return int64(t)
	case int64:
		return t
	case string:
		return PHPStringToInt(t)
	}
	return 0
}

// PHPStringToInt is (int) "text": the leading integer (after leading white space), 0 when there is none.
func PHPStringToInt(s string) int64 {
	s = strings.TrimLeft(s, " \t\n\r\v\f")
	end := 0
	if end < len(s) && (s[end] == '-' || s[end] == '+') {
		end++
	}
	for end < len(s) && s[end] >= '0' && s[end] <= '9' {
		end++
	}
	n, err := strconv.ParseInt(s[:end], 10, 64)
	if err != nil {
		// a float form or an overflow: PHP casts through float
		if f, e := strconv.ParseFloat(s[:end], 64); e == nil {
			return int64(f)
		}
		return 0
	}
	return n
}

// Isset is isset($row[$key]): the key is there and the value is not null.
func Isset(row map[string]any, key string) bool {
	v, ok := row[key]
	return ok && v != nil
}
