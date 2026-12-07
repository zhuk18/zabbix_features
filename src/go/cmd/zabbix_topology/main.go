/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

// zabbix_topology (server/004 part 2; specs/topology-9-separate-process.md §4): the executor of the topology runs as a
// process next to Zabbix server. It reads the database settings from zabbix_server.conf with the server's parser and
// Vault, connects with the server's database layer, and keeps the protocol of the run row that `ingest.php --worker`
// keeps (model §6.1 "Requests and the executor"): every poll it writes executor_seen_at; when a request waits and the
// lock is free (and the minimum interval allows a `data` request) it takes the request and the lock, runs one full run
// in this process with its heartbeat, writes the status and the summary, and frees the lock. SIGTERM and SIGINT stop it
// between runs (a run that works is finished first).
package main

import (
	"crypto/rand"
	"encoding/hex"
	"flag"
	"fmt"
	"os"
	"os/signal"
	"sync/atomic"
	"syscall"
	"time"

	"golang.zabbix.com/agent2/pkg/topology/ingest"
	"golang.zabbix.com/agent2/pkg/topology/runrow"
	"golang.zabbix.com/agent2/pkg/zbxtopodb"
)

func logf(format string, args ...any) {
	fmt.Fprintf(os.Stdout, "%s %s\n", time.Now().Format("2006-01-02 15:04:05"), fmt.Sprintf(format, args...))
}

type executor struct {
	lock        *zbxtopodb.Conn
	poll        int64
	minInterval int64
	passA       bool
	stop        atomic.Bool
}

func (x *executor) connectLock() error {
	if x.lock != nil {
		return nil
	}
	c, err := zbxtopodb.Open(false)
	if err != nil {
		return err
	}
	x.lock = c
	return nil
}

func (x *executor) dropLock() {
	if x.lock != nil {
		x.lock.Close()
		x.lock = nil
	}
}

// pollOnce: executor_seen_at, the decision, and a run when it should start (or always, with force).
func (x *executor) pollOnce(force bool) (string, error) {
	if err := x.connectLock(); err != nil {
		return "", err
	}
	now := time.Now().Unix()
	if err := runrow.Seen(x.lock, now); err != nil {
		x.dropLock()
		return "", err
	}
	row, err := runrow.Fetch(x.lock)
	if err != nil {
		x.dropLock()
		return "", err
	}
	d := runrow.Decision(row, now, x.minInterval)
	if force && d != "locked" {
		d = "start"
	}
	if d == "start" {
		return d, x.runOnce(row)
	}
	return d, nil
}

func (x *executor) runOnce(row *runrow.Row) error {
	buf := make([]byte, 6)
	_, _ = rand.Read(buf)
	runID := hex.EncodeToString(buf)
	host, _ := os.Hostname()
	owner := fmt.Sprintf("%s:%d:%s", host, os.Getpid(), runID)
	startedBy := "Zabbix server"
	if by, err := runrow.RequestedBy(x.lock); err == nil && by != "" {
		startedBy = by
	}
	reason := "request"
	if row != nil && row.RequestedReason != "" {
		reason = row.RequestedReason
	}
	now := time.Now().Unix()
	ok, err := runrow.Lock(x.lock, owner, now, startedBy, runID, true, true)
	if err != nil {
		return err
	}
	if !ok {
		logf("a %s request waits, but another run holds the lock: not started", reason)
		return nil
	}
	logf("a %s request waits: starting a run (%s)", reason, runID)

	db, err := zbxtopodb.Open(true)
	if err != nil {
		e := err.Error()
		_ = runrow.Write(x.lock, owner, "error", time.Now().Unix(), &e, nil)
		_ = runrow.Release(x.lock, owner)
		return err
	}
	defer db.Close()

	// the heartbeat on the lock connection while the run works on its own connection (the lock connection is used by nothing else meanwhile)
	var lost atomic.Bool
	done := make(chan struct{})
	go func() {
		t := time.NewTicker(runrow.HeartbeatEvery * time.Second)
		defer t.Stop()
		for {
			select {
			case <-done:
				return
			case <-t.C:
				alive, err := runrow.Heartbeat(x.lock, owner, time.Now().Unix())
				if err == nil && !alive {
					lost.Store(true)
				}
				_ = runrow.Seen(x.lock, time.Now().Unix())
			}
		}
	}()
	c := ingest.NewContext(now, lost.Load)
	c.PassAOnly = x.passA
	res := ingest.Execute(db, c)
	close(done)

	summ := res.Summ
	if summ == nil {
		summ = ingest.NewOMap()
	}
	summ.Set("stats", map[string]any{"seconds": time.Since(c.StartedAt).Seconds(), "stages": c.Stages, "queries": int64(db.Queries)})
	s := ingest.Encode(summ)
	if !lost.Load() {
		if err := runrow.Write(x.lock, owner, res.Status, time.Now().Unix(), res.Error, &s); err != nil {
			logf("the run row was not written: %v", err)
		}
		_ = runrow.Release(x.lock, owner)
	}
	if res.Error != nil {
		logf("the run ended with an error: %s", *res.Error)
	}
	logf("the run ended: %s in %.1f s, %d statements", res.Status, time.Since(c.StartedAt).Seconds(), db.Queries)
	return nil
}

func main() {
	conf := flag.String("c", "/etc/zabbix/zabbix_server.conf", "the configuration file of Zabbix server")
	poll := flag.Int64("poll", runrow.WorkerPoll, "seconds between two polls of the run row")
	minInterval := flag.Int64("min-interval", runrow.WorkerMinInterval, "the minimum seconds between the end of a run and a run for a data request")
	once := flag.Bool("once", false, "poll once and exit")
	runNow := flag.Bool("run-now", false, "with -once: run a full run now even when no request waits (the lab and the comparison)")
	passA := flag.Bool("pass-a", false, "server/004: stop the run after pass A (the comparison of pass A)")
	flag.Parse()

	if err := zbxtopodb.LoadConfig(*conf); err != nil {
		fmt.Fprintf(os.Stderr, "cannot read %s: %v\n", *conf, err)
		os.Exit(1)
	}
	if err := zbxtopodb.Credentials(); err != nil {
		fmt.Fprintf(os.Stderr, "cannot get the database credentials: %v\n", err)
		os.Exit(1)
	}
	if err := zbxtopodb.Connect(); err != nil { // initializes the database library (and checks the settings once)
		fmt.Fprintf(os.Stderr, "cannot connect to the database: %v\n", err)
		os.Exit(1)
	}
	zbxtopodb.Close()

	x := &executor{poll: *poll, minInterval: *minInterval, passA: *passA}
	if *once {
		d, err := x.pollOnce(*runNow)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		logf("poll: %s", d)
		return
	}

	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGTERM, syscall.SIGINT)
	go func() {
		<-sig
		x.stop.Store(true)
	}()
	logf("started (poll %d s, minimum interval %d s)", x.poll, x.minInterval)
	for !x.stop.Load() {
		if _, err := x.pollOnce(false); err != nil {
			logf("%v", err) // the database was away: the next poll tries again
		}
		for i := int64(0); i < x.poll*5 && !x.stop.Load(); i++ {
			time.Sleep(200 * time.Millisecond)
		}
	}
	x.dropLock()
	logf("stopped")
}
