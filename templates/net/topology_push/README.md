
# Topology by push

## Overview

Receives the network topology that an external collector sends with `zabbix_sender`: each rule is a Zabbix trapper low-level discovery rule with a topology prototype, one source per rule, so the
server stores the same rows as for "Topology by SNMP".

A collector sends a rule only when it was collected: a failed collection sends nothing and the last rows stay; `[]` means the table was read and has no rows.

Do not link this template together with "Topology by SNMP" for the same section and protocol: two rules would report the same data.

## Requirements

Zabbix version: 8.2 and higher.

## Tested versions

This template has been tested on:
- the collector of the topology lab (`push.py`)

## Configuration

> Zabbix should be configured according to the instructions in the [Templates out of the box](https://www.zabbix.com/documentation/8.2/manual/config/templates_out_of_the_box) section.

## Setup

Set `{$TOPOLOGY.PUSH.ALLOWED_HOSTS}` to the address of the machine that runs the collector, and link the template to the host of the device.

### Macros used

|Name|Description|Default|
|----|-----------|-------|
|{$TOPOLOGY.PUSH.ALLOWED_HOSTS}|<p>Who may send to the trapper rules and the heartbeat. An empty value allows nobody.</p>|`127.0.0.1,::1`|
|{$TOPOLOGY.PUSH.NODATA}|<p>Heartbeat silence that raises the trigger: twice the push interval.</p>|`10m`|

### Items

|Name|Description|Type|Key and additional info|
|----|-----------|----|-----------------------|
|Topology push heartbeat|<p>Sent on every run of the collector, even when every rule failed.</p>|Zabbix trapper|topology.push.heartbeat|

### Triggers

|Name|Description|Expression|Severity|Dependencies and additional info|
|----|-----------|----------|--------|--------------------------------|
|Topology push heartbeat missing on {HOST.NAME} for {$TOPOLOGY.PUSH.NODATA}|<p>The collector has not reported for twice its interval.</p>|`nodata(/Topology by push/topology.push.heartbeat,{$TOPOLOGY.PUSH.NODATA})`|Average||

### LLD rules

|Name|Description|Type|Key and additional info|
|----|-----------|----|-----------------------|
|Topology ports (push)|<p>One row per interface, sent by push.py.</p>|Zabbix trapper|topology.push.ports|
|Topology neighbors (LLDP, push)|<p>LLDP neighbors, sent by push.py with {#SOURCE} = lldp.</p>|Zabbix trapper|topology.push.lldp|

## Feedback

Please report any issues with the template at [`https://support.zabbix.com`](https://support.zabbix.com)

