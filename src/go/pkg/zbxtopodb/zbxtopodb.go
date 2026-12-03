/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

// Package zbxtopodb is the C layer of Zabbix server for the topology process (server/004 part 1): the server's
// configuration parser, its Vault code and its database layer, reached through cgo. The link flags come from
// the build command (see cmd/zabbix_topology_probe/build.sh), because they depend on the configure of the tree.
package zbxtopodb

/*
#cgo CFLAGS: -I${SRCDIR}/../../../../include -I${SRCDIR}/../../../../include/common -DHAVE_CONFIG_H
#include <stdlib.h>
#include "glue.h"
*/
import "C"

import (
	"errors"
	"unsafe"
)

func takeError(e *C.char) error {
	if e == nil {
		return errors.New("unknown error")
	}
	defer C.topo_free(unsafe.Pointer(e))
	return errors.New(C.GoString(e))
}

// LoadConfig parses zabbix_server.conf with the server's parser, reading only the database, Vault and TLS parameters.
func LoadConfig(file string) error {
	cf := C.CString(file)
	defer C.free(unsafe.Pointer(cf))
	var e *C.char
	if C.topo_load_config(cf, &e) != 0 {
		return takeError(e)
	}
	return nil
}

// Credentials gets the database user and password as the server does (Vault when it is configured).
func Credentials() error {
	var e *C.char
	if C.topo_credentials(&e) != 0 {
		return takeError(e)
	}
	return nil
}

// VaultConfigured tells whether the configuration names a Vault.
func VaultConfigured() bool { return C.topo_vault_configured() == 1 }

// Connect opens one connection with the server's database layer (DBTLS*, DBSchema, DBSocket as the server).
func Connect() error {
	var e *C.char
	if C.topo_connect(&e) != 0 {
		return takeError(e)
	}
	return nil
}

// RunRow returns the run row as text, or "" when there is none or the select failed.
func RunRow() string {
	r := C.topo_select_run_row()
	if r == nil {
		return ""
	}
	defer C.topo_free(unsafe.Pointer(r))
	return C.GoString(r)
}

// Close closes the connection.
func Close() { C.topo_close() }

// DBName and DBUser are the values that the configuration (and Vault) gave.
func DBName() string { return C.GoString(C.topo_cfg_dbname()) }
func DBUser() string { return C.GoString(C.topo_cfg_dbuser()) }
