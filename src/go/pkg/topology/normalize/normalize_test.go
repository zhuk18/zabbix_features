package normalize

import (
	"encoding/hex"
	"encoding/json"
	"os"
	"reflect"
	"regexp"
	"strings"
	"testing"
)

const casesFile = "../../../../../database/topology/discovery/normalization_cases.json"

type tcase struct {
	In  any `json:"in"`
	Out any `json:"out"`
}

func load(t *testing.T) map[string][]tcase {
	b, err := os.ReadFile(casesFile)
	if err != nil {
		t.Fatalf("read %s: %v", casesFile, err)
	}
	var c map[string][]tcase
	if err := json.Unmarshal(b, &c); err != nil {
		t.Fatal(err)
	}
	return c
}

func sp(p *string) any {
	if p == nil {
		return nil
	}
	return *p
}

// The case file of the normalization (the same that test_normalization.php reads), every group but local_port (a function of the run).
func TestCases(t *testing.T) {
	c := load(t)
	n := 0
	check := func(group string, in, got, want any) {
		n++
		if !reflect.DeepEqual(got, want) {
			gj, _ := json.Marshal(got)
			wj, _ := json.Marshal(want)
			ij, _ := json.Marshal(in)
			t.Errorf("%s %s: got %s, want %s", group, ij, gj, wj)
		}
	}
	for _, tc := range c["text_or_hex"] {
		raw, _ := hex.DecodeString(strings.ReplaceAll(tc.In.(string), " ", ""))
		check("text_or_hex", tc.In, TextOrHex(string(raw)), tc.Out)
	}
	for _, tc := range c["clean"] {
		check("clean", tc.In, sp(Clean(tc.In.(string))), tc.Out)
	}
	for _, tc := range c["name_key"] {
		check("name_key", tc.In, sp(NameKey(tc.In.(string))), tc.Out)
	}
	for _, tc := range c["numeric_id"] {
		var got any
		if v := NumericID(tc.In.(string)); v != nil {
			got = float64(*v)
		}
		check("numeric_id", tc.In, got, tc.Out)
	}
	for _, tc := range c["port_mac"] {
		in := tc.In.(map[string]any)
		var ports []*string
		for _, p := range in["ports"].([]any) {
			if p == nil {
				ports = append(ports, nil)
			} else {
				s := p.(string)
				ports = append(ports, &s)
			}
		}
		var got any
		if i := PortMac(in["mac"].(string), ports); i >= 0 {
			got = float64(i)
		}
		check("port_mac", tc.In, got, tc.Out)
	}
	for _, tc := range c["ip_text"] {
		check("ip_text", tc.In, sp(IPText(tc.In.(string))), tc.Out)
	}
	for _, tc := range c["man_addrs"] {
		check("man_addrs", tc.In, sp(Management(tc.In.(string))), tc.Out)
	}
	for _, tc := range c["cdp_id"] {
		got := []any{}
		for _, s := range CDPDeviceID(tc.In.(string)) {
			got = append(got, s)
		}
		check("cdp_id", tc.In, got, tc.Out)
	}
	for _, tc := range c["row"] {
		in := map[string]any{}
		for k, v := range tc.In.(map[string]any) {
			in[k] = v
		}
		got, _ := Row(in)
		var g any
		if got != nil {
			g = map[string]any(got)
		}
		check("row", tc.In, g, tc.Out)
	}
	for _, tc := range c["placeholder"] {
		v := tc.In.(string)
		row, problem := Row(map[string]any{"loc_chassis": v, "mac": v, "rem_chassis": v, "rem_chassis_type": "macAddress", "rem_sysname": "x"})
		n++
		if tc.Out == nil {
			mac, _ := row["mac"].(string)
			if row == nil || IsPlaceholderMac(&mac) || !Isset(row, "loc_chassis") {
				t.Errorf("placeholder %q: got %v %q", v, row, problem)
			}
		} else {
			normal := tc.Out.(string)
			up := ASCIIUpper(normal)
			if row == nil || problem != "" || Isset(row, "loc_chassis") || row["mac"] != normal || row["rem_chassis"] != normal || !IsPlaceholderMac(&normal) || !IsPlaceholderMac(&up) {
				t.Errorf("placeholder %q: got %v %q", v, row, problem)
			}
		}
	}
	t.Logf("%d cases", n)
}

// The tables are the same as the code copies in TopologyNormalize.php.
func TestTablesEqualPHP(t *testing.T) {
	b, err := os.ReadFile("../../../../../database/topology/discovery/ingest/TopologyNormalize.php")
	if err != nil {
		t.Fatal(err)
	}
	pair := regexp.MustCompile(`\['([^']*)', '([^']*)'\],`)
	src := string(b)
	forms := src[strings.Index(src, "const TOPO_PORT_NAME_FORMS"):strings.Index(src, "// END port-name-forms.tsv")]
	names := src[strings.Index(src, "const TOPO_DEFAULT_NAMES"):strings.Index(src, "// END default-names.tsv")]
	var f, d [][2]string
	for _, m := range pair.FindAllStringSubmatch(forms, -1) {
		f = append(f, [2]string{m[1], m[2]})
	}
	for _, m := range pair.FindAllStringSubmatch(names, -1) {
		d = append(d, [2]string{m[1], m[2]})
	}
	if !reflect.DeepEqual(f, PortNameForms) {
		t.Errorf("port name forms differ from the PHP: %v", f)
	}
	if !reflect.DeepEqual(d, DefaultNames) {
		t.Errorf("default names differ from the PHP: %v", d)
	}
}
