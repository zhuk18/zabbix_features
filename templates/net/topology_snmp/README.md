
# Topology by SNMP

## Overview

Collects the network topology of a device by SNMP through low-level discovery: the device itself, its interfaces and its neighbors (LLDP, CDP, MNDP).

One SNMP `walk[]` master item feeds one dependent discovery rule, "Topology discovery". Its preprocessing step "SNMP walk to topology rows" reads the sources device, ports, LLDP, CDP and MNDP,
and the topology prototype of the rule maps the rows to the sections Device, Port and Neighbor. The master item keeps no history: every value confirms that the links are alive.

A device without the LLDP or CDP MIB gives no rows of that source, so the template can be linked to a mixed fleet. The rule fails when the device has no IF-MIB.

## Requirements

Zabbix version: 8.2 and higher.

## Tested versions

This template has been tested on:
- recorded SNMP walks of switches and routers

## Configuration

> Zabbix should be configured according to the instructions in the [Templates out of the box](https://www.zabbix.com/documentation/8.2/manual/config/templates_out_of_the_box) section.

## Setup

Add an SNMP interface to the host and link the template.

### Items

|Name|Description|Type|Key and additional info|
|----|-----------|----|-----------------------|
|Topology walk: interfaces, LLDP, CDP|<p>One walk of IF-MIB, LLDP-MIB and CISCO-CDP-MIB; feeds the discovery rule.</p>|SNMP agent|topology.walk.core<p>**Update**: 30m</p>|

### LLD rule Topology discovery

|Name|Description|Type|Key and additional info|
|----|-----------|----|-----------------------|
|Topology discovery|<p>The device itself, its interfaces and its neighbors.</p>|Dependent item|topology.discovery<p>**Master item**: topology.walk.core</p>|

## Feedback

Please report any issues with the template at [`https://support.zabbix.com`](https://support.zabbix.com)

