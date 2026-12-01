<?php

declare(strict_types=1);

/**
 * test_zabbix_links.php — every link of the topology page and of its controllers to a Zabbix page names a page that this tree has (task 149 part 5; Dima, 2026-11-30): a PHP file in `ui/`
 * (`history.php`) or an action that the router has (`zabbix.php?action=...`, `setArgument('action', ...)`, `setArgument('popup', ...)`, which is an action too). Source scan, no database.
 * It fails on `host_discovery.php` (a page of an older Zabbix: the discovery rules are `zabbix.php?action=lldrule.list`, their form `action=popup&popup=lldrule.edit`).
 *
 * Usage: php test_zabbix_links.php
 */

$ui = realpath(__DIR__.'/../../../ui');
$router = (string) file_get_contents($ui.'/include/classes/mvc/CRouter.php');
preg_match_all("/^\s*'([a-z0-9_.]+)'\s*=>\s*\[/m", $router, $m);
$actions = array_flip($m[1]);

$files = array_merge(glob($ui.'/app/views/monitoring.topology*.php') ?: [], glob($ui.'/app/views/js/monitoring.topology*.php') ?: [], glob($ui.'/app/controllers/CControllerTopology*.php') ?: [],
	glob($ui.'/include/classes/topology/*.php') ?: [], [$ui.'/js/topology.graph.js']);
$failed = 0;
$checked = 0;
$check = static function (bool $ok, string $what, string $where) use (&$failed, &$checked): void {
	$checked++;
	echo ($ok ? '  ok: ' : '  FAIL: ').$what.' ('.$where.')'."\n";
	$failed += $ok ? 0 : 1;
};
foreach ($files as $file) {
	$lines = file($file);
	foreach ($lines as $n => $line) {
		if (preg_match('~^\s*(//|\*|/\*)~', $line)) {
			continue;      // a comment names pages too, but builds no link
		}
		$where = basename($file).':'.($n + 1);
		if (preg_match_all("/new CUrl\('([A-Za-z0-9_]+\.php)'/", $line, $found)) {
			foreach ($found[1] as $page) {
				$check(is_file($ui.'/'.$page), "the page {$page} exists in ui/", $where);
			}
		}
		// a literal URL in a string: file.php?...
		if (preg_match_all("/['\"`]([A-Za-z0-9_]+\.php)\?/", $line, $found)) {
			foreach ($found[1] as $page) {
				if (!str_contains($page, '.js.php') && !str_starts_with($page, 'monitoring.')) {
					$check(is_file($ui.'/'.$page), "the page {$page} exists in ui/", $where);
				}
			}
		}
		if (preg_match_all('/action=([a-z][a-z0-9]*(?:\.[a-z0-9]+)+)/', $line, $found)) {
			foreach ($found[1] as $action) {
				$check(isset($actions[$action]), "the action {$action} is in the router", $where);
			}
		}
		if (preg_match_all("/setArgument\('(?:action|popup)', '([a-z][a-z0-9]*(?:\.[a-z0-9]+)+)'/", $line, $found)) {
			foreach ($found[1] as $action) {
				$check(isset($actions[$action]), "the action or popup {$action} is in the router", $where);
			}
		}
	}
}
// task 153 part 2 (model 2.140, FR-C 0.69 V-26): every link that leads to the snapshots leads to the Snapshots view: a URL that carries a snapshot argument (`filter_snapshot_state`, `filter_state`,
// `snapshot_page`) comes from a statement that names `view` VIEW_SNAPSHOTS: the URL variable is followed back to its definition (through `clone`), a chain is read in the lines around it
$leading = 0;
$names_snapshots = static function (array $lines, int $n, ?string $variable, int $depth = 0) use (&$names_snapshots): bool {
	if ($variable === null) {
		return str_contains(implode('', array_slice($lines, max(0, $n - 4), 9)), 'VIEW_SNAPSHOTS');
	}
	for ($i = $n; $i >= 0; $i--) {
		if (preg_match('/^\s*'.preg_quote($variable, '/').'\s*=\s*(.*)$/', $lines[$i], $m)) {
			$statement = $m[1];
			for ($j = $i + 1; $j < count($lines) && !preg_match('/;\s*$/', $lines[$j - 1]); $j++) {
				$statement .= $lines[$j];
			}
			if (str_contains($statement, 'VIEW_SNAPSHOTS')) {
				return true;
			}
			if ($depth < 3 && preg_match('/clone\s+(\$[a-z_]+)/', $statement, $c)) {
				return $names_snapshots($lines, $i, $c[1], $depth + 1);
			}

			return false;
		}
	}

	return false;
};
foreach ($files as $file) {
	$lines = file($file);
	foreach ($lines as $n => $line) {
		if (preg_match('~^\s*(//|\*|/\*)~', $line) || !preg_match("/'filter_snapshot_state'|'filter_state'|filter_snapshot_unsupported|'snapshot_page'/", $line)
				|| preg_match("/=> 'in |=> 'ge 1'|hasInput|getInput|->addVar|setActiveTab|radio\(/", $line)) {
			continue;
		}
		$where = basename($file).':'.($n + 1);
		$variable = preg_match("/(\\$[a-z_]+)\)?\s*->setArgument\('(filter_snapshot|filter_state|snapshot_page)/", $line, $m) ? $m[1] : null;
		$leading++;
		$check($names_snapshots($lines, $n, $variable), "the link with the snapshot argument at {$where} leads to the Snapshots view", $where);
		// task 155 part 3 (model 2.142): a link with a filter shows it and does not change the kept filter: no `filter_set` in the link (Apply of the row sets it, a link does not)
		$check(!str_contains(implode('', array_slice($lines, max(0, $n - 1), 4)), "'filter_set'"), "and the link does not set filter_set, so it does not change the kept filter ({$where})", $where);
		$check(!str_contains($line, 'filter_snapshot_unsupported'), "and it does not use the old argument filter_snapshot_unsupported ({$where})", $where);
		$check(!str_contains($line, 'VIEW_LASTRUN') && !str_contains($line, "'lastrun'") && !str_contains($line, 'view=lastrun'), "and not to the last run view ({$where})", $where);
	}
}
$check($leading >= 4, 'the scan found the links that lead to the Snapshots (the state links, the Not supported link, the pages, the old snapshot line, the empty graph lines): at least 4', (string) $leading);
$check($checked > 20, 'the scan found the links of the page (more than 20)', (string) $checked);
echo $failed === 0 ? "\nAll link checks passed ({$checked}).\n" : "\n{$failed} of {$checked} link checks failed.\n";
exit($failed === 0 ? 0 : 1);
