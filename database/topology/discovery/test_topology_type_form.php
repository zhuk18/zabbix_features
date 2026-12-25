#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_topology_type_form.php — release 1 has three row types (model 2.105 §5.1, 2.121; LLD spec 2.22 §2.6; task 138), checked in PHP:
 * CTopologySection still names the reserved types 3 and 4 for display and keeps their contract (the server and the contract table).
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
check(CTopologySection::getLabel(ZBX_TOPOLOGY_SECTION_LEARNED_MACS) === 'Learned MACs' && CTopologySection::getLabel(ZBX_TOPOLOGY_SECTION_LAG) === 'LAG membership', 'a rule that still has a reserved type (data of an earlier build) is named in the list');
check(CTopologySection::getContract(ZBX_TOPOLOGY_SECTION_LEARNED_MACS) !== null && CTopologySection::getContract(ZBX_TOPOLOGY_SECTION_LAG) !== null, 'the contract of the reserved types stays (the server table is compared with it)');

// task 214: the rule form has no Topology type any more (the kind of a rule is its topology prototype), the checks of its select and hint are gone with it

echo "\nAll topology type form checks passed ({$checks}).\n";
