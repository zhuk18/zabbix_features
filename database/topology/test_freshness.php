#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_freshness.php — the one definition of the freshness threshold (topology-1-model.md "Freshness threshold"):
 * the text of the setting "Link is stale after" turned into seconds. No database.
 */

require_once __DIR__.'/../../ui/include/classes/topology/CTopologyFreshness.php';

function check(bool $condition, string $description): void {
	if (!$condition) {
		fwrite(STDERR, "FAIL: {$description}\n");
		exit(1);
	}
	echo "  ok: {$description}\n";
}

check(CTopologyFreshness::FRESH_DEFAULT === 604800 && CTopologyFreshness::FRESH_MIN === 60, 'default (7 days) and minimum (60 s)');
check(CTopologyFreshness::freshSeconds(null) === 604800, 'no row: default');
foreach (['1m' => 60, '60' => 60, '1h' => 3600, '1d' => 86400, '7d' => 604800, '2w' => 1209600] as $text => $seconds) {
	check(CTopologyFreshness::freshSeconds((string) $text) === $seconds, 'setting '.json_encode((string) $text).' = '.$seconds.' s');
}
foreach (['59', '59s', '0', '', '-100', '60.5', '6e2', '1y', 'abc'] as $bad) {
	check(CTopologyFreshness::freshSeconds($bad) === 604800, 'rejected '.json_encode($bad).': default');
}

echo "\n=== the allowed age of a snapshot (model 2.96 section 6.2, FR-B D-55) ===\n";
check(CTopologyFreshness::AGE_INTERVALS === 3 && CTopologyFreshness::AGE_MIN === 600, 'constants: 3 intervals, minimum 600 s');
foreach (['30s' => 30, '30' => 30, '5m' => 300, '1h' => 3600, '2d' => 172800, '1w' => 604800, '30m;50s/1-7,00:00-24:00' => 1800, '1m;wd1-5h9-18' => 60] as $text => $seconds) {
	check(CTopologyFreshness::intervalSeconds((string) $text) === $seconds, 'interval '.json_encode((string) $text).' = '.$seconds.' s (flexible and scheduling parts are not used)');
}
foreach ([null, '', '0', '0;50s/1-7,00:00-24:00', 'wd1-5h9-18', '{$DELAY}', 'abc', '-5m', '1.5h', '10x'] as $text) {
	check(CTopologyFreshness::intervalSeconds($text) === null, 'no base for '.json_encode($text));
}
check(CTopologyFreshness::allowedAge(1800, 604800) === 5400, 'interval 30m: 3 x 1800 = 5400 s');
check(CTopologyFreshness::allowedAge(60, 604800) === 600, 'interval 1m: 180 s is below the minimum: 600 s');
check(CTopologyFreshness::allowedAge(600, 604800) === 1800, 'interval 10m: 1800 s');
check(CTopologyFreshness::allowedAge(86400, 604800) === 259200, 'interval 1d: 3 days');
check(CTopologyFreshness::allowedAge(604800, 604800) === 604800, 'interval 1w: 3 weeks is cut to the threshold');
check(CTopologyFreshness::allowedAge(1800, 3600) === 3600 && CTopologyFreshness::allowedAge(60, 60) === 60, 'never longer than the threshold (also below the minimum: freshness_seconds 60 keeps working)');
check(CTopologyFreshness::allowedAge(null, 604800) === 604800 && CTopologyFreshness::allowedAge(null, 60) === 60, 'no base: the threshold');
echo "\nAll checks passed.\n";
