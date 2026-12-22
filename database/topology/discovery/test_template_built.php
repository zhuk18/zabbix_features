<?php

/**
 * The committed "Topology by SNMP" template (templates/net/topology_snmp) must be what build_template.php writes: the YAML is generated, edit the builder.
 * No database, no server.
 * Usage: test_template_built.php
 */

$committed = __DIR__.'/../../../templates/net/topology_snmp/template_net_topology_snmp.yaml';
$built = tempnam(sys_get_temp_dir(), 'tpl');
exec(escapeshellarg(PHP_BINARY).' '.escapeshellarg(__DIR__.'/build_template.php').' '.escapeshellarg($built), $output, $code);
$same = $code === 0 && file_get_contents($built) === file_get_contents($committed);
unlink($built);
echo $same ? "  ok: the committed template is what the builder writes\n"
	: "FAIL: the committed template differs from the builder's (exit {$code}) ".implode("\n", $output)."\n";
exit($same ? 0 : 1);
