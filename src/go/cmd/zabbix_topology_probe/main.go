/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

// zabbix_topology_probe (server/004 part 1): parses zabbix_server.conf with the server's parser, gets the database
// credentials as the server does, connects with the server's database layer, selects the run row and closes.
package main

import (
	"flag"
	"fmt"
	"os"

	"golang.zabbix.com/agent2/pkg/zbxtopodb"
)

func main() {
	conf := flag.String("c", "/etc/zabbix/zabbix_server.conf", "the configuration file of Zabbix server")
	flag.Parse()
	step := func(name string, err error) {
		if err != nil {
			fmt.Fprintf(os.Stderr, "%s: %v\n", name, err)
			os.Exit(1)
		}
		fmt.Printf("%s: ok\n", name)
	}
	step("parse the configuration", zbxtopodb.LoadConfig(*conf))
	fmt.Printf("  DBName %q, DBUser %q, Vault configured: %v\n", zbxtopodb.DBName(), zbxtopodb.DBUser(), zbxtopodb.VaultConfigured())
	step("credentials", zbxtopodb.Credentials())
	step("connect", zbxtopodb.Connect())
	fmt.Printf("  run row: %q\n", zbxtopodb.RunRow())
	zbxtopodb.Close()
	fmt.Println("closed")
}
