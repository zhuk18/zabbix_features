#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * Builds templates/net/topology_snmp/template_net_topology_snmp.yaml ("Topology by SNMP") — topology-2-lld-delivery.md "Template Topology by SNMP".
 *
 * One SNMP walk[] master item (IF-MIB, LLDP-MIB, CISCO-CDP-MIB, MIKROTIK-MIB mtxrNeighborTable, IP-MIB address columns; every 30m, no history, no preprocessing; FR-B D-31: no bridge and no LAG table in release 1) and one DEPENDENT
 * discovery rule "Topology discovery" (LLD spec 2.34 §5, D121) with two preprocessing steps (LLD spec §4, D221): "SNMP walk to JSON", one column of the walk for each line, and JavaScript, which makes
 * the rows of the sources device, ports, lldp, cdp, mndp and ipaddr (no Learned MACs and no LAG); no LLD macro paths, and a topology prototype with neighbors (D209).
 *
 * The script is topology_rows.js beside this file: its only source. The columns that it reads are listed below.
 *
 * The template replaced a temporary one; it uses the same master item key on purpose: Zabbix refuses to link both to one host.
 *
 * Usage: build_template.php [output-file]   (default: the file in templates/net/topology_snmp)
 */

$output = $argv[1] ?? __DIR__.'/../../../templates/net/topology_snmp/template_net_topology_snmp.yaml';

// The walk of the master item (LLD spec 2.31 §5).
$walk_oids = ['1.3.6.1.2.1.1.5', '1.3.6.1.2.1.2.2.1', '1.3.6.1.2.1.31.1.1.1.1', '1.3.6.1.2.1.31.1.1.1.15', '1.3.6.1.2.1.31.1.1.1.18',
	'1.0.8802.1.1.2.1.3.2', '1.0.8802.1.1.2.1.3.7', '1.0.8802.1.1.2.1.4.1', '1.0.8802.1.1.2.1.4.2',
	'1.3.6.1.4.1.9.9.23.1.2.1.1', '1.3.6.1.4.1.9.9.23.1.3.1',
	'1.0.8802.1.1.2.1.3.3', '1.0.8802.1.1.2.1.3.6', '1.3.6.1.4.1.9.9.23.1.3.4', '1.0.8802.1.1.2.1.3.1',
	'1.3.6.1.4.1.14988.1.1.11.1.1',	// mtxrNeighborTable (MNDP, LLD spec 2.41 §5)
	// IP-MIB, two columns of each address table (D253)
	'1.3.6.1.2.1.4.20.1.2', '1.3.6.1.2.1.4.20.1.3', '1.3.6.1.2.1.4.34.1.3', '1.3.6.1.2.1.4.34.1.5'];

// The check against the JS reference (step_golden/walk_oids.txt, the walk of the JavaScript reference that the step was made from; it keeps the tables of release 3): the walk above is the JS walk without the LAG and
// FDB tables, plus the OIDs that the JS rules never read (CDP, and the local LLDP scalars of the Device rule). Every one of the two differences is named here.
$release_3 = ['1.2.840.10006.300.43.1.2.1.1.13',							// dot3adAggPortAttachedAggID
	'1.3.6.1.2.1.17.1.4.1.2', '1.3.6.1.2.1.17.7.1.2.2.1', '1.3.6.1.2.1.17.4.3.1'];		// dot1dBasePortIfIndex, Q-BRIDGE FDB, BRIDGE FDB
$native_only = ['1.3.6.1.4.1.9.9.23.1.2.1.1', '1.3.6.1.4.1.9.9.23.1.3.1', '1.3.6.1.4.1.9.9.23.1.3.4',	// cdpCacheTable, cdpGlobalRun, cdpGlobalDeviceId
	'1.0.8802.1.1.2.1.3.1', '1.0.8802.1.1.2.1.3.3', '1.0.8802.1.1.2.1.3.6',	// lldpLocChassisIdSubtype, lldpLocSysName, lldpLocSysCapEnabled
	'1.3.6.1.4.1.14988.1.1.11.1.1',						// mtxrNeighborTable
	'1.3.6.1.2.1.4.20.1.2', '1.3.6.1.2.1.4.20.1.3', '1.3.6.1.2.1.4.34.1.3', '1.3.6.1.2.1.4.34.1.5'];	// IP-MIB

$listed = array_values(array_filter(array_map('trim', file(__DIR__.'/step_golden/walk_oids.txt'))));
$expected = array_merge(array_diff($listed, $release_3), $native_only);

if (array_diff($release_3, $listed) || array_diff($expected, $walk_oids) || array_diff($walk_oids, $expected)
		|| count($walk_oids) !== count($expected)) {
	fwrite(STDERR, "The walk of build_template.php is not the walk of step_golden/walk_oids.txt without the LAG and FDB tables, plus the native-only OIDs.\n");
	exit(1);
}

$uuid = static function (string $seed): string {
	$hex = md5('topology-by-snmp:'.$seed);

	// UUIDv4 shape: version nibble 4, variant 8..b — the importer validates it.
	return substr($hex, 0, 12).'4'.substr($hex, 13, 3).dechex(8 + (hexdec($hex[16]) & 3)).substr($hex, 17, 15);
};

// The columns of the first step (LLD spec §4.1): macro => OID. The macros are names of columns, never macros of the contract, so a raw row can't be taken for a topology row. The rows are by index only,
// so the result is only the input of the script. LLD spec 2.22 §5: release 1 has no Learned MACs and LAG; their tables are not in the walk.
$columns = [
	'IF.NAME' => '1.3.6.1.2.1.31.1.1.1.1', 'IF.DESCR' => '1.3.6.1.2.1.2.2.1.2', 'IF.ALIAS' => '1.3.6.1.2.1.31.1.1.1.18',
	'IF.TYPE' => '1.3.6.1.2.1.2.2.1.3', 'IF.MAC' => '1.3.6.1.2.1.2.2.1.6', 'IF.ADMIN' => '1.3.6.1.2.1.2.2.1.7',
	'IF.OPER' => '1.3.6.1.2.1.2.2.1.8', 'IF.HIGHSPEED' => '1.3.6.1.2.1.31.1.1.1.15', 'IF.SPEED' => '1.3.6.1.2.1.2.2.1.5',
	'LOC.CTYPE' => '1.0.8802.1.1.2.1.3.1', 'LOC.CHASSIS' => '1.0.8802.1.1.2.1.3.2', 'LOC.SYSNAME' => '1.0.8802.1.1.2.1.3.3',
	'LOC.CAP' => '1.0.8802.1.1.2.1.3.6', 'LOC.CDPID' => '1.3.6.1.4.1.9.9.23.1.3.4',
	'LP.TYPE' => '1.0.8802.1.1.2.1.3.7.1.2', 'LP.ID' => '1.0.8802.1.1.2.1.3.7.1.3', 'LP.DESC' => '1.0.8802.1.1.2.1.3.7.1.4',
	'REM.CTYPE' => '1.0.8802.1.1.2.1.4.1.1.4', 'REM.CHASSIS' => '1.0.8802.1.1.2.1.4.1.1.5', 'REM.PTYPE' => '1.0.8802.1.1.2.1.4.1.1.6',
	'REM.PORT' => '1.0.8802.1.1.2.1.4.1.1.7', 'REM.PDESC' => '1.0.8802.1.1.2.1.4.1.1.8', 'REM.SYSNAME' => '1.0.8802.1.1.2.1.4.1.1.9',
	'REM.SDESC' => '1.0.8802.1.1.2.1.4.1.1.10', 'REM.CAP' => '1.0.8802.1.1.2.1.4.1.1.12',
	'ADDR.IF' => '1.0.8802.1.1.2.1.4.2.1.3',	// lldpRemManAddrTable: only its index is read
	'CDP.ATYPE' => '1.3.6.1.4.1.9.9.23.1.2.1.1.3', 'CDP.ADDR' => '1.3.6.1.4.1.9.9.23.1.2.1.1.4', 'CDP.VER' => '1.3.6.1.4.1.9.9.23.1.2.1.1.5',
	'CDP.DEV' => '1.3.6.1.4.1.9.9.23.1.2.1.1.6', 'CDP.PORT' => '1.3.6.1.4.1.9.9.23.1.2.1.1.7', 'CDP.PLAT' => '1.3.6.1.4.1.9.9.23.1.2.1.1.8',
	'CDP.CAP' => '1.3.6.1.4.1.9.9.23.1.2.1.1.9', 'CDP.RUN' => '1.3.6.1.4.1.9.9.23.1.3.1',
	'MNDP.IP' => '1.3.6.1.4.1.14988.1.1.11.1.1.2', 'MNDP.MAC' => '1.3.6.1.4.1.14988.1.1.11.1.1.3', 'MNDP.VER' => '1.3.6.1.4.1.14988.1.1.11.1.1.4',
	'MNDP.PLAT' => '1.3.6.1.4.1.14988.1.1.11.1.1.5', 'MNDP.IDENT' => '1.3.6.1.4.1.14988.1.1.11.1.1.6', 'MNDP.IF' => '1.3.6.1.4.1.14988.1.1.11.1.1.8',
	'IPV4.IF' => '1.3.6.1.2.1.4.20.1.2', 'IPV4.MASK' => '1.3.6.1.2.1.4.20.1.3', 'IPV6.IF' => '1.3.6.1.2.1.4.34.1.3', 'IPV6.PREFIX' => '1.3.6.1.2.1.4.34.1.5'
];

// Every column is under an OID of the walk.
foreach ($columns as $oid) {
	if (!array_filter($walk_oids, static fn (string $root): bool => str_starts_with($oid.'.', $root.'.'))) {
		fwrite(STDERR, "The column {$oid} of the first step is not in the walk of the master item.\n");
		exit(1);
	}
}

// The script as a YAML literal block, each line under the indent of the parameter.
$script = preg_replace('/^(?=.)/m', str_repeat(' ', 18), rtrim((string) file_get_contents(__DIR__.'/topology_rows.js'), "\n"));

$yaml = <<<YAML
zabbix_export:
  version: '8.2'
  template_groups:
    - uuid: {$uuid('group')}
      name: 'Templates/Network devices'
  templates:
    - uuid: {$uuid('template')}
      template: 'Topology by SNMP'
      name: 'Topology by SNMP'
      description: |
        Collects the network topology through Zabbix low-level discovery (topology-2-lld-delivery.md). One SNMP
        walk[] master item feeds one dependent discovery rule, "Topology discovery", which has a topology prototype. Its
        preprocessing has two steps: "SNMP walk to JSON" reads the columns of the walk, and JavaScript makes from them the
        rows of the sources device, ports, LLDP, CDP, MNDP and IP addresses. The master item stores no history and has no preprocessing: every value is a confirmation that the links are alive.

        The rule gives no Device, LLDP or CDP rows when the device does not have that MIB, so the template can be applied to a mixed fleet. It fails when there is no IF-MIB.

        Replaces "Topology by SNMP (temporary JS)"; the two cannot be linked to one host.
      groups:
        - name: 'Templates/Network devices'
      items:
        - uuid: {$uuid('item:core')}
          name: 'Topology walk: interfaces, LLDP, CDP'
          type: SNMP_AGENT
          snmp_oid: 'walk[
YAML;
$yaml .= implode(',', $walk_oids)."]'\n";
$yaml .= <<<YAML
          key: topology.walk.core
          delay: '{\$TOPOLOGY.INTERVAL}'
          history: '0'
          trends: '0'
          value_type: TEXT
          description: 'One walk of IF-MIB, LLDP-MIB, CISCO-CDP-MIB, the MikroTik neighbor table (MNDP) and the IP addresses of IP-MIB; feeds the rule "Topology discovery".'
      discovery_rules:

YAML;

$yaml .= "        - uuid: {$uuid('rule:topology.discovery')}\n";
$yaml .= "          name: 'Topology discovery'\n";
$yaml .= "          type: DEPENDENT\n";
$yaml .= "          key: topology.discovery\n";
$yaml .= "          enabled_lifetime_type: DISABLE_NEVER\n";
$yaml .= "          description: 'The device itself, its interfaces, its IP addresses and its LLDP, CDP and MNDP neighbors, all from one walk.'\n";
$yaml .= "          topology_prototypes:\n";
$yaml .= "            - uuid: e95eac3f57944d1cad47ccb9051b0852\n";
$yaml .= "          master_item:\n            key: topology.walk.core\n";
$yaml .= "          preprocessing:\n";
$yaml .= "            - type: SNMP_WALK_TO_JSON\n";
$yaml .= "              parameters:\n";

foreach ($columns as $macro => $oid) {
	// format 0: the value of the walk as it is
	$yaml .= "                - '{#{$macro}}'\n                - {$oid}\n                - '0'\n";
}

$yaml .= "            - type: JAVASCRIPT\n";
$yaml .= "              parameters:\n";
$yaml .= "                - |\n{$script}\n";
$yaml .= "      macros:\n";
$yaml .= "        - macro: '{\$TOPOLOGY.INTERVAL}'\n";
$yaml .= "          value: 30m\n";
$yaml .= "          description: 'Update interval of the walk. A longer interval delays the changes of the graph, and data is old after 3 intervals.'\n";

file_put_contents($output, $yaml);
echo "wrote {$output} (".strlen($yaml)." bytes)\n";
