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
$check($checked > 20, 'the scan found the links of the page (more than 20)', (string) $checked);
echo $failed === 0 ? "\nAll link checks passed ({$checked}).\n" : "\n{$failed} of {$checked} link checks failed.\n";
exit($failed === 0 ? 0 : 1);
