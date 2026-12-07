/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package normalize

// The code copies of normalization/port-name-forms.tsv and normalization/default-names.tsv, as TOPO_PORT_NAME_FORMS and
// TOPO_DEFAULT_NAMES of TopologyNormalize.php (the same order; the test compares them with the PHP file).

// PortNameForms: [long form, short form], the longest first.
var PortNameForms = [][2]string{
	{"twentyfivegigabitethernet", "twe"},
	{"hundredgigabitethernet", "hu"},
	{"fortygigabitethernet", "fo"},
	{"tengigabitethernet", "te"},
	{"twogigabitethernet", "tw"},
	{"xgigabitethernet", "xge"},
	{"gigabitethernet", "gi"},
	{"twentyfivegige", "twe"},
	{"fastethernet", "fa"},
	{"port-channel", "po"},
	{"hundredgige", "hu"},
	{"fortygige", "fo"},
	{"ethernet", "et"},
	{"tengige", "te"},
	{"eth", "et"},
	{"ge", "gi"},
}

// DefaultNames: [exact|regex, value].
var DefaultNames = [][2]string{
	{"exact", "switch"},
	{"exact", "router"},
	{"exact", "amnesiac"},
	{"exact", "mikrotik"},
	{"exact", "ubnt"},
	{"exact", "huawei"},
	{"exact", "h3c"},
	{"regex", "hp-[0-9]{4}[a-z]*(-[0-9a-z]+)*"},
	{"regex", "aruba-[0-9]{4}[a-z]*(-[0-9a-z]+)*"},
}
