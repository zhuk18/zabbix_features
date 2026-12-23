#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_junction_segment.php — server/051 part 2, UI 0.14 §12.6 "One segment, one Junction" (D143). No database: the pure class CTopologyJunction on rows of fixtures.
 * Devices: 1 A, 2 B, 3 C (reporters, Ports 11, 12, 13), 4 N (not a reporter), 5 D (a reporter, Port 15).
 */

require_once __DIR__.'/../../ui/include/classes/topology/CTopologyJunction.php';

function check(bool $condition, string $description, $detail = null): void {
	if (!$condition) {
		fwrite(STDERR, "FAIL: {$description}".($detail !== null ? ' '.json_encode($detail) : '')."\n");
		exit(1);
	}
	echo "  ok: {$description}\n";
}

/** The rows of one reporter Port: it sees $devices in one rule $rule. */
function rows(int $port, array $devices, int $rule = 1, string $outcome = 'ambiguous'): array {
	return array_map(static fn (int $device): array => ['itemid' => $rule + $port * 100, 'port_id' => $port, 'device_id' => $device, 'outcome' => $outcome], $devices);
}

$reporters = ['11' => '1', '12' => '2', '13' => '3', '15' => '5', '16' => '1'];
$ids = static fn (array $junctions): array => array_map(static fn (array $j): string => $j['port_id'].':'.implode(',', $j['device_ids']).($j['stale'] ? ':stale' : ''), $junctions);

// three reporters, each seeing the other two and one non-reporter on one port
$rows = array_merge(rows(11, [2, 3, 4]), rows(12, [1, 3, 4]), rows(13, [1, 2, 4]));
$out = CTopologyJunction::project($rows, [], null, $reporters);
check(count($out) === 1, 'three reporters of one segment: one node', $out);
check($out[0]['port_id'] === '11' && $out[0]['device_ids'] === ['2', '3', '4'], 'the node sits at the lowest anchor Port (Device 1) and has the three other Devices', $out[0]);
check(array_column($out[0]['parts'], 'port_id') === ['11', '12', '13'] && array_column($out[0]['parts'], 'reporter') === ['1', '2', '3'], 'three parts, three anchor ports (three port labels), four Devices in the segment', $out[0]['parts']);
check($out[0]['stale'] === false, 'not stale');

// one reporter (3) sees one Device fewer: its segment is another one, so it stays apart ("equal sets only", no guessing); the two reporters with equal segments are one node
$rows = array_merge(rows(11, [2, 3, 4]), rows(12, [1, 3, 4]), rows(13, [1, 2]));
$out = CTopologyJunction::project($rows, [], null, $reporters);
check(count($out) === 2 && isset($out[0]['parts']) && array_column($out[0]['parts'], 'port_id') === ['11', '12'] && !isset($out[1]['parts']) && $out[1]['port_id'] === '13', 'Reporter 3 sees one Device fewer: it keeps its Junction; 1 and 2 are equal and merge', $ids($out));
// every reporter with a different segment: no merge at all
$out = CTopologyJunction::project(array_merge(rows(11, [2, 3, 4]), rows(12, [1, 4]), rows(13, [1, 2])), [], null, $reporters);
check(count($out) === 3 && !isset($out[0]['parts']) && !isset($out[1]['parts']) && !isset($out[2]['parts']), 'three different segments: three Junctions, no merge', $ids($out));
$out = CTopologyJunction::project(array_merge(rows(11, [2, 3, 4]), rows(12, [1, 3, 4]), rows(13, [1, 2, 4, 5])), [], null, $reporters);
check(count($out) === 2 && isset($out[0]['parts']) && $out[1]['port_id'] === '13' && !isset($out[1]['parts']), 'one reporter sees one Device more: it stays apart', $ids($out));

// two ports of one reporter with the same segment: two Junctions
$rows = array_merge(rows(11, [2, 4]), rows(16, [2, 4]), rows(12, [1, 4]));
$out = CTopologyJunction::project($rows, [], null, $reporters);
check(count($out) === 3 && !isset($out[0]['parts']), 'two ports of one reporter in one segment: each keeps its Junction (no node of them)', $ids($out));
// the same two ports and two other reporters of the segment: the two other parts merge, the ports of the Device with two do not
$rows = array_merge(rows(11, [2, 3, 4]), rows(16, [2, 3, 4]), rows(12, [1, 3, 4]), rows(13, [1, 2, 4]));
$out = CTopologyJunction::project($rows, [], null, $reporters);
check(count($out) === 3 && isset($out[1]['parts']) && array_column($out[1]['parts'], 'port_id') === ['12', '13'] && !isset($out[0]['parts']) && !isset($out[2]['parts']), 'a Device with two parts in the segment keeps both apart; the other two reporters merge', $ids($out));

// a user who cannot see Device 3 (a reporter): the merge on the visible Devices, no hidden Device in the node
$rows = array_merge(rows(11, [2, 3, 4]), rows(12, [1, 3, 4]), rows(13, [1, 2, 4]));
$visible = ['1' => true, '2' => true, '4' => true];
$out = CTopologyJunction::project($rows, [], $visible, $reporters);
check(count($out) === 1, 'Device 3 hidden: the node of 1 and 2 only; the Port of the hidden reporter 3 makes no Junction (access spec §3.4, task 242 part 7)', $ids($out));
$merged = array_values(array_filter($out, static fn (array $j): bool => isset($j['parts'])))[0] ?? null;
check($merged !== null && array_column($merged['parts'], 'reporter') === ['1', '2'] && $merged['device_ids'] === ['2', '4'] && !in_array('3', $merged['device_ids'], true), 'the node shows no hidden Device', $merged);
// a hidden non-reporter
$out = CTopologyJunction::project(array_merge(rows(11, [2, 3, 4]), rows(12, [1, 3, 4]), rows(13, [1, 2, 4])), [], ['1' => true, '2' => true, '3' => true], $reporters);
check(count($out) === 0 || (count($out) === 1 && !in_array('4', $out[0]['device_ids'], true)), 'Device 4 hidden: no hidden Device in the result', $out);
check(count($out) === 1 && isset($out[0]['parts']) && $out[0]['device_ids'] === ['2', '3'], 'Device 4 hidden: one node of the three reporters (segments equal on the visible Devices)', $out);
// a hidden reporter whose Port has two visible Devices: no Junction there (nothing hints at it)
check(CTopologyJunction::project(rows(13, [1, 2]), [], ['1' => true, '2' => true], $reporters) === [], 'the anchor Device is hidden: no Junction, although both Devices behind the Port are visible');
// with two reporters of the segment hidden, the visible one has a plain Junction, not a merged node
$out = CTopologyJunction::project(array_merge(rows(11, [2, 3, 4]), rows(12, [1, 3, 4]), rows(13, [1, 2, 4])), [], ['1' => true, '4' => true], $reporters);
check($out === [], 'one visible reporter with one visible Device behind its Port: no projection', $out);
// fewer than two visible Devices: none
check(CTopologyJunction::project(rows(11, [2, 4]), [], ['2' => true], $reporters) === [], 'fewer than two visible Devices: no projection');

// stale: one part stale, one fresh: the node is not stale; all parts stale: stale
$rows = array_merge(rows(11, [2, 3, 4]), rows(12, [1, 3, 4], 1, 'old_snapshot'), rows(13, [1, 2, 4]));
$out = CTopologyJunction::project($rows, [], null, $reporters);
check(count($out) === 1 && $out[0]['stale'] === false, 'one part stale, two fresh: the node is not stale', $out);
check(array_column($out[0]['parts'], 'stale') === [false, true, false], 'the stale part says so (its line is drawn stale)', $out[0]['parts']);
$rows = array_merge(rows(11, [2, 3, 4], 1, 'old_snapshot'), rows(12, [1, 3, 4], 1, 'old_snapshot'), rows(13, [1, 2, 4], 1, 'old_snapshot'));
$out = CTopologyJunction::project($rows, [], null, $reporters);
check(count($out) === 1 && $out[0]['stale'] === true, 'all parts stale: the node is stale', $out);

// an active manual link on one anchor Port: that part is no Junction and takes no part in the merge
$rows = array_merge(rows(11, [2, 3, 4]), rows(12, [1, 3, 4]), rows(13, [1, 2, 4]));
$out = CTopologyJunction::project($rows, ['13' => true], null, $reporters);
check(count($out) === 1 && array_column($out[0]['parts'] ?? [], 'port_id') === ['11', '12'], 'a manual link on Port 13: no part from 13; Ports 11 and 12 (equal segments of their own rows) are one node', $out);

// a rule of its own for each Port: the rows of two rules on one Port are not combined (unchanged)
$rows = array_merge(rows(11, [2, 3], 1), rows(11, [4], 2));
check((CTopologyJunction::project($rows, [], null, $reporters)[0]['device_ids'] ?? null) === ['2', '3'], 'rows of two rules are not combined (unchanged)');

echo "all junction segment checks passed\n";
