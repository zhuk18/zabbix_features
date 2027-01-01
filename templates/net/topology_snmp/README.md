
# Topology by SNMP

## Overview

Collects the network topology of a device by SNMP through low-level discovery: the device itself, its interfaces, the IP addresses of the interfaces and the neighbors (LLDP, CDP, MNDP).

One SNMP `walk[]` master item feeds one dependent discovery rule, "Topology discovery", and the topology prototype of the rule maps its rows to the sections Device, Port, Neighbor and Address. The master item
keeps no history: every value confirms that the links are alive.

The rule makes its rows in two preprocessing steps:

1. "SNMP walk to JSON" reads the columns of the walk, one line for each. The macros of this step are names of columns (`{#IF.NAME}`, `{#REM.PORT}`), not the macros of the topology contract.
2. JavaScript makes from them the rows of the sources device, ports, LLDP, CDP, MNDP and ipaddr, and says for each source whether the walk has its MIB.

The IP addresses come from IP-MIB, four columns only: `ipAdEntIfIndex` and `ipAdEntNetMask` of `ipAddrTable` for IPv4, `ipAddressIfIndex` and `ipAddressPrefix` of `ipAddressTable` for IPv6. Loopback, link-local,
unspecified and multicast addresses are left out. A device without these tables gives no address rows. The addresses are shown on the ports and found by "Find a device"; no link or device depends on them.

To collect from another source (CLI, REST API), copy the rule and change the script: the output `{"data": [...], "topology": {"sources": [...]}}` is all that low-level discovery needs. A change of the
template does not reach a copy.

A device without the LLDP or CDP MIB gives no rows of that source, so the template can be linked to a mixed fleet. The rule fails when the device has no IF-MIB (the walk has no `ifType`).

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
|Topology walk: interfaces, LLDP, CDP|<p>One walk of IF-MIB, LLDP-MIB, CISCO-CDP-MIB, the MikroTik neighbor table (MNDP) and the IP addresses of IP-MIB; feeds the rule "Topology discovery".</p>|SNMP agent|topology.walk.core<p>**Update**: 30m</p>|

### LLD rule Topology discovery

|Name|Description|Type|Key and additional info|
|----|-----------|----|-----------------------|
|Topology discovery|<p>The device itself, its interfaces, their IP addresses and the neighbors.</p>|Dependent item|topology.discovery<p>**Master item**: topology.walk.core</p>|

## Feedback

Please report any issues with the template at [`https://support.zabbix.com`](https://support.zabbix.com)

