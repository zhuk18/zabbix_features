#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * Builds template_topology_by_snmp.yaml ("Topology by SNMP") — topology-2-lld-delivery.md "Template Topology by SNMP".
 *
 * One SNMP walk[] master item (IF-MIB, LLDP-MIB, CISCO-CDP-MIB; every 30m, no history, no preprocessing; FR-B D-31: no bridge and no LAG table in release 1) and four DEPENDENT
 * discovery rules (device, ports, LLDP, CDP; no Learned MACs and no LAG rule), each with exactly one preprocessing step "SNMP walk to topology rows": no JavaScript, no LLD macro paths.
 *
 * It replaces "Topology by SNMP (temporary JS)" (template_topology_by_snmp_js.yaml, built from lld_js/). The two use
 * the same item and rule keys on purpose: Zabbix refuses to link both to one host.
 *
 * Usage: build_template.php [output-file]   (default: template_topology_by_snmp.yaml next to this script)
 */

$output = $argv[1] ?? __DIR__.'/template_topology_by_snmp.yaml';

// The walk of the master item (LLD spec 2.31 §5).
$walk_oids = ['1.3.6.1.2.1.1.5', '1.3.6.1.2.1.2.2.1', '1.3.6.1.2.1.31.1.1.1.1', '1.3.6.1.2.1.31.1.1.1.15', '1.3.6.1.2.1.31.1.1.1.18',
	'1.0.8802.1.1.2.1.3.2', '1.0.8802.1.1.2.1.3.7', '1.0.8802.1.1.2.1.4.1', '1.0.8802.1.1.2.1.4.2',
	'1.3.6.1.4.1.9.9.23.1.2.1.1', '1.3.6.1.4.1.9.9.23.1.3.1',
	'1.0.8802.1.1.2.1.3.3', '1.0.8802.1.1.2.1.3.6', '1.3.6.1.4.1.9.9.23.1.3.4', '1.0.8802.1.1.2.1.3.1'];

// The check against the JS reference (lld_js/walk_oids.txt, which also feeds the temporary JS template and keeps the tables of release 3): the walk above is the JS walk without the LAG and
// FDB tables, plus the OIDs that the JS rules never read (CDP, and the local LLDP scalars of the Device rule). Every one of the two differences is named here.
$release_3 = ['1.2.840.10006.300.43.1.2.1.1.13',							// dot3adAggPortAttachedAggID
	'1.3.6.1.2.1.17.1.4.1.2', '1.3.6.1.2.1.17.7.1.2.2.1', '1.3.6.1.2.1.17.4.3.1'];		// dot1dBasePortIfIndex, Q-BRIDGE FDB, BRIDGE FDB
$native_only = ['1.3.6.1.4.1.9.9.23.1.2.1.1', '1.3.6.1.4.1.9.9.23.1.3.1', '1.3.6.1.4.1.9.9.23.1.3.4',	// cdpCacheTable, cdpGlobalRun, cdpGlobalDeviceId
	'1.0.8802.1.1.2.1.3.1', '1.0.8802.1.1.2.1.3.3', '1.0.8802.1.1.2.1.3.6'];		// lldpLocChassisIdSubtype, lldpLocSysName, lldpLocSysCapEnabled

$listed = array_values(array_filter(array_map('trim', file(__DIR__.'/lld_js/walk_oids.txt'))));
$expected = array_merge(array_diff($listed, $release_3), $native_only);

if (array_diff($release_3, $listed) || array_diff($expected, $walk_oids) || array_diff($walk_oids, $expected)
		|| count($walk_oids) !== count($expected)) {
	fwrite(STDERR, "The walk of build_template.php is not the walk of lld_js/walk_oids.txt without the LAG and FDB tables, plus the native-only OIDs.\n");
	exit(1);
}

$uuid = static function (string $seed): string {
	$hex = md5('topology-by-snmp:'.$seed);

	// UUIDv4 shape: version nibble 4, variant 8..b — the importer validates it.
	return substr($hex, 0, 12).'4'.substr($hex, 13, 3).dechex(8 + (hexdec($hex[16]) & 3)).substr($hex, 17, 15);
};

// key, name, topology type, step source, missing MIB action, master. An empty result for everything but ports: a template
// applied to a mixed fleet must not turn "the device has no CDP" into an unsupported rule.
// Ports stay "error": no IF-MIB means the walk itself is broken.
$rules = [
	['key' => 'topology.device', 'name' => 'Topology device (own identity)', 'topology_type' => 'DEVICE', 'source' => 'device',
		'missing' => 'empty', 'master' => 'topology.walk.core',
		'description' => 'The device itself: own chassis id, system name, CDP device ID and capabilities (LLDP-MIB local scalars, cdpGlobalDeviceId).'],
	['key' => 'topology.ports', 'name' => 'Topology ports', 'topology_type' => 'PORTS', 'source' => 'ports',
		'missing' => 'error', 'master' => 'topology.walk.core',
		'description' => 'One row per interface (IF-MIB ifTable / ifXTable).'],
	['key' => 'topology.lldp', 'name' => 'Topology neighbors (LLDP)', 'topology_type' => 'NEIGHBORS', 'source' => 'lldp',
		'missing' => 'empty', 'master' => 'topology.walk.core',
		'description' => 'LLDP neighbors (LLDP-MIB lldpRemTable), joined to the local ifIndex.'],
	['key' => 'topology.cdp', 'name' => 'Topology neighbors (CDP)', 'topology_type' => 'NEIGHBORS', 'source' => 'cdp',
		'missing' => 'empty', 'master' => 'topology.walk.core',
		'description' => 'CDP neighbors (CISCO-CDP-MIB cdpCacheTable).']
];
// LLD spec 2.22 §5 (model 2.121): release 1 has no Learned MACs and LAG rules (FR-B D-31 [Rel 3]); they come back in release 3 with the sources `fdb` and `lag`, and with their tables in the walk.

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
        walk[] master item feeds four dependent discovery rules (Device, Ports, LLDP, CDP); each rule has one preprocessing
        step "SNMP walk to topology rows" and one topology prototype (kind Device, Ports or Neighbors) that maps the rows to the evidence of that kind. The master item
        stores no history and has no preprocessing: every value is a confirmation that the links are alive.

        The rules for Device, LLDP and CDP return an empty result when the device does not have that MIB,
        so the template can be applied to a mixed fleet. The ports rule fails when there is no IF-MIB.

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
          delay: 30m
          history: '0'
          trends: '0'
          value_type: TEXT
          description: 'One walk of IF-MIB, LLDP-MIB and CISCO-CDP-MIB; feeds the device, ports, LLDP and CDP rules.'
      discovery_rules:

YAML;

foreach ($rules as $rule) {
	$yaml .= "        - uuid: {$uuid('rule:'.$rule['key'])}\n";
	$yaml .= "          name: '{$rule['name']}'\n";
	$yaml .= "          type: DEPENDENT\n";
	$yaml .= "          key: {$rule['key']}\n";
	$yaml .= "          lifetime_type: DELETE_NEVER\n";
	$yaml .= "          enabled_lifetime_type: DISABLE_NEVER\n";
	$yaml .= "          description: '{$rule['description']}'\n";
	// task 214: the kind of a rule is a topology prototype (no field is mapped: the contract macros of the step are used as they are);
	// the source of a Neighbors prototype follows the step
	$yaml .= "          topology_prototypes:\n            - kind: {$rule['topology_type']}\n";

	if ($rule['topology_type'] === 'NEIGHBORS') {
		$yaml .= "              source: ".strtoupper($rule['source'])."\n";
	}

	$yaml .= "          master_item:\n            key: {$rule['master']}\n";
	$yaml .= "          preprocessing:\n";
	$yaml .= "            - type: SNMP_WALK_TO_TOPOLOGY\n";
	$yaml .= "              parameters:\n";
	$yaml .= "                - {$rule['source']}\n";
	$yaml .= "                - {$rule['missing']}\n";
	$yaml .= "                - '20'\n";
}

file_put_contents($output, $yaml);
echo "wrote {$output} (".strlen($yaml)." bytes)\n";
