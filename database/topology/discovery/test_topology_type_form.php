#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_topology_type_form.php — release 1 offers four topology types and four step sources (model 2.105 §5.1, 2.121; LLD spec 2.22 §2.6, §4.2; task 138), checked in PHP, not in a browser:
 *   - (task 214: the rule form with the select of the type is gone; the types are still the kinds of the prototypes) of those;
 *   - CTopologySection refuses the reserved types 3 and 4 (the list that the API validates against) and still names them for display and keeps their contract (the server and the contract table);
 *   - the step form (the partial of the preprocessing tab and its script) offers the sources ports, LLDP, CDP and Device, and has no MAC limit field.
 * No database.
 *
 * Usage: test_topology_type_form.php
 */

$ui = realpath(__DIR__.'/../../../ui');
chdir($ui);
set_include_path($ui);
require_once 'include/classes/core/CAutoloader.php';
$checks = 0;
function check(bool $ok, string $what, $detail = null): void {
	global $checks;
	$checks++;
	if (!$ok) {
		fwrite(STDERR, "FAIL: {$what}".($detail !== null ? ' '.json_encode($detail) : '')."\n");
		exit(1);
	}
	echo "  ok: {$what}\n";
}

foreach (['debug', 'gettextwrapper', 'defines', 'func', 'html', 'perm', 'users', 'validate', 'locales', 'db'] as $file) {
	require_once "include/{$file}.inc.php";
}
$loader = new CAutoloader();
$loader->addNamespace('', array_map(static fn (string $path): string => "{$ui}/include/classes/{$path}", [
	'api', 'api/services', 'api/helpers', 'api/item_types', 'api/managers', 'api/clients', 'api/wrappers', 'core', 'data',
	'mvc', 'db', 'debug', 'validators', 'validators/schema', 'validators/string', 'validators/object', 'helpers', 'json',
	'routing', 'controllers', 'user', 'topology', 'parsers', 'parsers/results', 'regexp', 'macros', 'items', 'triggers', 'html', 'html/widgets', 'html/interfaces', 'html/svg', 'html/partials'
]));
$loader->register();

echo "=== CTopologySection ===\n";
check(CTopologySection::getTypes() === [0, 1, 2, 5], 'the types of release 1: 0, 1, 2, 5', CTopologySection::getTypes());
check(array_values(CTopologySection::getLabels()) === ['None', 'Port', 'Neighbor', 'Device'], 'the labels of the types: None, Port, Neighbor, Device', CTopologySection::getLabels());
check(array_values(CTopologySection::getImportAcceptedStrings()) === ['NONE', 'PORTS', 'NEIGHBORS', 'DEVICE'], 'the import accepts NONE, PORTS, NEIGHBORS, DEVICE only', CTopologySection::getImportAcceptedStrings());
check(array_values(CTopologySection::getExportAllStrings()) === ['NONE', 'PORTS', 'NEIGHBORS', 'LEARNED_MACS', 'LAG', 'DEVICE'] && array_keys(CTopologySection::getExportAllStrings()) === [0, 1, 2, 3, 4, 5], 'the export writes all six values of model 5.1', CTopologySection::getExportAllStrings());
check(CTopologySection::getLabel(ZBX_TOPOLOGY_SECTION_LEARNED_MACS) === 'Learned MACs' && CTopologySection::getLabel(ZBX_TOPOLOGY_SECTION_LAG) === 'LAG membership', 'a rule that still has a reserved type (data of an earlier build) is named in the list');
check(CTopologySection::getContract(ZBX_TOPOLOGY_SECTION_LEARNED_MACS) !== null && CTopologySection::getContract(ZBX_TOPOLOGY_SECTION_LAG) !== null, 'the contract of the reserved types stays (the server table is compared with it)');
check(CTopologySection::getStepSources() === ['ports', 'lldp', 'cdp', 'mndp', 'device'], 'the step sources of release 1 (mndp: D137)', CTopologySection::getStepSources());
check(ZBX_TOPOLOGY_SECTION_LEARNED_MACS === 3 && ZBX_TOPOLOGY_SECTION_LAG === 4 && ZBX_PREPROC_TOPOLOGY_SOURCE_FDB === 'fdb' && ZBX_PREPROC_TOPOLOGY_SOURCE_LAG === 'lag', 'the constants stay: the numbers do not move later');

// task 214: the rule form has no Topology type any more (the kind of a rule is its topology prototype), the checks of its select and hint are gone with it

echo "=== the step form ===\n";
$partial = (string) file_get_contents($ui.'/app/partials/item.edit.preprocessing.tab.php');
$script = (string) file_get_contents($ui.'/app/partials/js/item.edit.preprocessing.tab.js.php');
check(str_contains($partial, 'ZBX_PREPROC_TOPOLOGY_SOURCES_RELEASE_1') && str_contains($partial, 'preprocessing[#{rowNum}][params_0]'), 'the form has the list of sources (LLD spec 2.34), with those of release 1 in its hint');
check(!str_contains($partial, 'ZBX_PREPROC_TOPOLOGY_SOURCE_FDB') && !str_contains($partial, 'ZBX_PREPROC_TOPOLOGY_SOURCE_LAG') && !str_contains($partial, 'Learned MACs') && !str_contains($partial, 'LAG members'), 'the form does not offer fdb and lag');
check(!str_contains($partial, 'MAC limit') && !str_contains($partial, 'topology-mac-limit') && !str_contains($script, 'topology-mac-limit') && !str_contains($script, 'TOPOLOGY_SOURCE_FDB'), 'the form has no MAC limit field and the script does not handle it');
check(ZBX_PREPROC_TOPOLOGY_SOURCES_RELEASE_1 === ['ports', 'lldp', 'cdp', 'mndp', 'device'], 'the validators of the step (API and form) use the list of release 1');

echo "\nAll topology type form checks passed ({$checks}).\n";
