/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package ingest

import "fmt"

// LinkReporterSelf is IngestLinks::linkReporterSelf: the reporter's Device is represented by its own Host node.
func (r *Run) LinkReporterSelf(device int64, hostid, label string) {
	host := r.FindOrCreateHostNode(hostid)
	if r.Promote(device, host, "reporter_self") {
		fmt.Printf("OK: reporter '%s' device #%d represented_by its own host node #%d (matched_by: reporter_self)\n", label, device, host)
		return
	}
	if len(r.query(fmt.Sprintf("SELECT 1 FROM topo_nodes WHERE id=%d AND type='device' AND represented_by_node_id=%d", device, host), 1)) == 0 {
		fmt.Printf("CONFLICT: reporter '%s' device #%d or its host node #%d already has a represented_by link to something else — leaving it in place (1:1 constraint)\n", label, device, host)
	}
}
