/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

package zbxtopodb

/*
#include <stdlib.h>
#include "glue.h"
*/
import "C"

import (
	"errors"
	"fmt"
	"strconv"
	"unsafe"
)

// ErrDown is the answer of a statement when the database is down (a connection opened with Once).
var ErrDown = errors.New("the database is down")

// Field is one value of a row: Valid is false for SQL NULL.
type Field struct {
	S     string
	Valid bool
}

// Int gives the value as an integer (0 for NULL or text that is not a number).
func (f Field) Int() int64 {
	if !f.Valid {
		return 0
	}
	v, _ := strconv.ParseInt(f.S, 10, 64)
	return v
}

// Conn is one connection of the server's database layer. A Conn is not safe for concurrent use.
type Conn struct {
	c       unsafe.Pointer
	Queries int // statements sent on this connection
}

// Open opens a connection. reconnect: the layer reconnects and repeats a statement while the database is down (the
// behaviour of the server's processes); else a statement gives ErrDown.
func Open(reconnect bool) (*Conn, error) {
	var e *C.char
	r := 0
	if reconnect {
		r = 1
	}
	c := C.topo_conn_open(C.int(r), &e)
	if c == nil {
		return nil, takeError(e)
	}
	return &Conn{c: c}, nil
}

// Close closes the connection.
func (db *Conn) Close() {
	if db.c != nil {
		C.topo_conn_close(db.c)
		db.c = nil
	}
}

// Exec runs a statement that is not a select; it gives the number of rows changed.
func (db *Conn) Exec(sql string) (int, error) {
	cs := C.CString(sql)
	defer C.free(unsafe.Pointer(cs))
	db.Queries++
	rc := int(C.topo_conn_exec(db.c, cs))
	switch {
	case rc == -2:
		return 0, ErrDown
	case rc < 0:
		return 0, fmt.Errorf("the statement failed: %.200s", sql)
	}
	return rc, nil
}

// Query runs a select of ncols columns and gives all its rows.
func (db *Conn) Query(sql string, ncols int) ([][]Field, error) {
	cs := C.CString(sql)
	defer C.free(unsafe.Pointer(cs))
	db.Queries++
	r := C.topo_conn_select(db.c, cs)
	if r == nil {
		return nil, fmt.Errorf("the select failed: %.200s", sql)
	}
	defer C.topo_result_free(r)
	var rows [][]Field
	for {
		row := C.topo_result_fetch(r)
		if row == nil {
			break
		}
		out := make([]Field, ncols)
		for i := 0; i < ncols; i++ {
			f := C.topo_row_field(row, C.int(i))
			if f != nil {
				out[i] = Field{S: C.GoString(f), Valid: true}
			}
		}
		rows = append(rows, out)
	}
	return rows, nil
}

// QueryRow gives the first row of a select, or nil.
func (db *Conn) QueryRow(sql string, ncols int) ([]Field, error) {
	rows, err := db.Query(sql, ncols)
	if err != nil || len(rows) == 0 {
		return nil, err
	}
	return rows[0], nil
}

// Begin, Commit and Rollback are the transaction of the connection.
func (db *Conn) Begin() error {
	db.Queries++
	if C.topo_conn_begin(db.c) != 0 {
		return errors.New("begin failed")
	}
	return nil
}

func (db *Conn) Commit() error {
	db.Queries++
	if C.topo_conn_commit(db.c) != 0 {
		return errors.New("commit failed")
	}
	return nil
}

func (db *Conn) Rollback() error {
	db.Queries++
	if C.topo_conn_rollback(db.c) != 0 {
		return errors.New("rollback failed")
	}
	return nil
}

// Quote gives the string as an SQL literal, escaped by the server's layer.
func (db *Conn) Quote(s string) string {
	cs := C.CString(s)
	defer C.free(unsafe.Pointer(cs))
	e := C.topo_conn_escape(db.c, cs)
	defer C.topo_free(unsafe.Pointer(e))
	return "'" + C.GoString(e) + "'"
}

// LastInsertID gives the id of the last row that an INSERT made on this connection (MySQL).
func (db *Conn) LastInsertID() (int64, error) {
	row, err := db.QueryRow("SELECT LAST_INSERT_ID()", 1)
	if err != nil || row == nil {
		return 0, fmt.Errorf("no last insert id: %v", err)
	}
	return row[0].Int(), nil
}

// IsPostgreSQL tells the database type of the build.
func IsPostgreSQL() bool { return C.topo_db_type() == 2 }
