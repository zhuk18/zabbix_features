<?php

declare(strict_types=1);

/**
 * manual_samename_check.php — server/053 part 4, model 2.193 §9.7 "Same name on create" (D147 item 6): CTopologyPrototype::findManualSameName(), the answer of `topology.devices.samename`
 * (the question of the create form). Fixture nodes (ids 9100000000701 and up) in a transaction that is ROLLED BACK; the visibility is a closure (the page passes CTopologyVisibility::devices()).
 *
 * Usage: php manual_samename_check.php            (exit 1 when a check fails)
 */

require_once __DIR__.'/bootstrap.php';

$failed = 0;
function check(bool $condition, string $description, string $detail = ''): void {
	global $failed;
	echo ($condition ? '  ok: ' : '  FAIL: ').$description.($condition || $detail === '' ? '' : ' '.$detail)."\n";
	$failed += $condition ? 0 : 1;
}

DBstart();
try {
	$now = time();
	$node = static function (int $id, array $attrs) use ($now): void {
		DBexecute('INSERT INTO topo_nodes (id,type,attrs,created_at,updated_at) VALUES ('.$id.','.zbx_dbstr('device').','.zbx_dbstr(json_encode($attrs)).','.$now.','.$now.')');
	};
	$node(9100000000701, ['sysname' => 'Zz Switch Alpha', 'source' => 'manual', 'created_by' => '5', 'last_seen' => $now]);
	$node(9100000000702, ['sysname' => 'zz-switch-beta', 'source' => 'manual', 'created_by' => '6', 'last_seen' => $now]);
	$node(9100000000703, ['sysname' => 'zz-switch-gamma', 'last_seen' => $now]);      // discovered
	$all = static fn (array $ids): array => $ids;
	$ids = static fn (array $found): array => array_column($found, 'id');

	check($ids(CTopologyPrototype::findManualSameName('zz switch alpha', $all)) === ['9100000000701'], 'the same name key (case): the manual Device is found');
	check($ids(CTopologyPrototype::findManualSameName('  ZZ-SWITCH-BETA(SN123)', $all)) === ['9100000000702'], 'the name key ignores a final group in parentheses and the case');
	check(CTopologyPrototype::findManualSameName('zz-switch-gamma', $all) === [], 'a discovered Device with the same name: no question');
	check(CTopologyPrototype::findManualSameName('zz-switch-delta', $all) === [], 'another name: no question');
	check(CTopologyPrototype::findManualSameName('', $all) === [] && CTopologyPrototype::findManualSameName('  ', $all) === [], 'an empty name: no question');
	check(CTopologyPrototype::findManualSameName('zz switch alpha', static fn (array $ids): array => []) === [], 'a manual Device that the user cannot see: no question (the visibility closure)');
	$two = CTopologyPrototype::findManualSameName('zz switch alpha', static fn (array $ids): array => array_values(array_filter($ids, static fn (string $id): bool => $id === '9100000000701')));
	check($two === [['id' => '9100000000701', 'name' => 'Zz Switch Alpha']], 'the answer has the id and the name of the existing Device (the link of the question)', json_encode($two));
} finally {
	DBend(false);
}
check(DBfetch(DBselect('SELECT COUNT(*) AS c FROM topo_nodes WHERE id>=9100000000701'), false)['c'] === '0', 'the fixture is rolled back');

exit($failed ? 1 : 0);
