<?php

/**
 * The view "Snapshots" of the topology page (topology-1-model.md 2.140 §12.7; FR-C 0.69 V-26): the state of the snapshot of every topology rule, read now, no run needed. Only for the Super admin (A-6). Moved
 * unchanged from the last run view (the list, its states, "Not supported" and its error, the ignored value, the filters, the pagination). Every string from the network or the server (a host name, a rule name,
 * the error of a rule) is data: it goes through the tag classes, which escape it (§13). Included by monitoring.topology.view.php, which builds the header (`$html_page`).
 *
 * @var CView $this
 * @var array $data
 * @var CHtmlPage $html_page
 */

$time = static fn (?int $clock): string => $clock ? zbx_date2str(DATE_TIME_FORMAT_SECONDS, $clock) : '–';
$snapshots_url = (new CUrl('zabbix.php'))->setArgument('action', 'topology.view')->setArgument('view', CControllerTopologyView::VIEW_SNAPSHOTS);

// ---- the filter: one row under the page header, as the graph filter (model 2.142 §12.7, 2.98; FR-C 0.70 V-26; D38) ----
// Hosts (multiselect), Snapshot (Any, Fresh, Old, Not used, No data) and State (Any, Normal, Not supported), Apply and Reset. Kept in the profile of the user (web.topology.snapshots.filter.*): Apply keeps it
// (filter_set), Reset clears it (filter_rst); a link that names a field shows it and does not keep it. The state `none` is shown as "No data"; its value in the URL and the code stays `none`.
$snapshot_state_names = ['fresh' => _('Fresh'), 'old' => _('Old'), 'not_used' => _('Not used'), 'none' => _('No data')];
$rule_state_names = [CTopologyPrototype::RULE_STATE_NORMAL => _('Normal'), CTopologyPrototype::RULE_STATE_NOT_SUPPORTED => _('Not supported')];
$radio = static function (string $name, ?string $value, array $names, string $id): CRadioButtonList {
	$list = (new CRadioButtonList($name, $value ?? 'any'))->setModern()->addValue(_('Any'), 'any', $id.'-any');
	foreach ($names as $key => $label) {
		$list->addValue($label, $key, $id.'-'.$key);
	}

	return $list;
};
$filter_form = (new CForm('get'))
	->setId('topology-snapshots-filter')
	->addClass('topology-filter-bar')
	->addClass('topology-filter-wrap')
	->addVar('action', 'topology.view')
	->addVar('view', CControllerTopologyView::VIEW_SNAPSHOTS)
	->addVar('filter_set', '1')
	->addItem([
		(new CDiv([
			new CLabel(_('Hosts'), 'filter_hostids__ms'),
			(new CMultiSelect([
				'name' => 'filter_hostids[]',
				'object_name' => 'hosts',
				'data' => $data['filter']['hosts'],
				'popup' => ['parameters' => [
					'srctbl' => 'hosts', 'srcfld1' => 'hostid', 'dstfrm' => 'topology-snapshots-filter', 'dstfld1' => 'filter_hostids_', 'real_hosts' => 1
				]]
			]))->setWidth(260)
		]))->addClass('topology-filter-field'),
		(new CDiv([new CLabel(_('Snapshot')), $radio('filter_snapshot_state', $data['snapshot_state'], $snapshot_state_names, 'topology-snapshot-state')]))->addClass('topology-filter-field'),
		(new CDiv([new CLabel(_('State')), $radio('filter_state', $data['rule_state'], $rule_state_names, 'topology-rule-state')]))->addClass('topology-filter-field'),
		(new CSubmitButton(_('Apply')))->addClass(ZBX_STYLE_BTN_ALT)->setId('topology-snapshots-apply'),
		(new CRedirectButton(_('Reset'), (clone $snapshots_url)->setArgument('filter_rst', '1')))->addClass(ZBX_STYLE_BTN_ALT)->setId('topology-snapshots-reset')
	]);
$html_page->addItem((new CTag('style', true, '.topology-filter-bar{display:flex;align-items:center;gap:8px 12px;flex-wrap:nowrap;flex:0 0 auto;margin-bottom:12px;padding:6px 10px;border:1px solid #d9d9d9;background:#fbfbfb}'.
	'.topology-filter-field{display:flex;align-items:center;gap:6px;flex-wrap:nowrap;white-space:nowrap}.topology-filter-bar label{font-size:12px;color:#1f2933;margin-right:4px}'.
	'.topology-filter-bar.topology-filter-wrap{flex-wrap:wrap}')));
$html_page->addItem($filter_form);

// ---- the snapshots (2.104; FR-C V-18 item 3, V-26 since 0.69) ----
// One row for each topology rule of a host (disabled ones too): the state of its snapshot is computed when the list is read, with the allowed age of the rule. The filter row above applies.
$snapshot_url = clone $snapshots_url;      // 2.140: the links of the list lead to the Snapshots view (the moved code named the last run view)
$html_page->addItem(new CTag('h4', true, _('Snapshots')));

$snapshots = $data['snapshots'];
// 2.156 (FR-C V-26, FR-B D-58): an empty or partial snapshot says why, one line for each reason that applies. A snapshot written before the upgrade has rows_received 0: no line about the filter.
// 2.167 (D81): the lines of the MIB and of the dropped rows come only from a rule with the native step (mib_state not 0); the line of the MIB names the source of the step.
$reasons = static function (array $snapshot): array {
	$lines = [];
	if ($snapshot['mib_state'] === CTopologyPrototype::MIB_STATE_NOT_FOUND) {
		$lines[] = $snapshot['step_source'] !== null
			? _s('The walk has no %1$s MIB', CTopologyType::sourceLabel($snapshot['step_source']))
			: _('The walk has no MIB of the step');
	}
	if ($snapshot['mib_state'] !== CTopologyPrototype::MIB_STATE_NOT_CHECKED && $snapshot['rows_dropped'] > 0) {
		$lines[] = _n('%1$s row dropped by the step', '%1$s rows dropped by the step', $snapshot['rows_dropped']);
	}
	if ($snapshot['rows_received'] > $snapshot['rows_total']) {
		$filtered = $snapshot['rows_received'] - $snapshot['rows_total'];
		$lines[] = _n('%1$s row removed by the LLD filter', '%1$s rows removed by the LLD filter', $filtered);
	}
	if ($snapshot['rows_total'] > $snapshot['rows_valid']) {
		$refused = $snapshot['rows_total'] - $snapshot['rows_valid'];
		$lines[] = _n('%1$s row refused by the row contract', '%1$s rows refused by the row contract', $refused);
	}

	return array_map(static fn (string $line): CDiv => (new CDiv($line))->addClass(ZBX_STYLE_GREY)->addClass('topology-snapshot-reason'), $lines);
};
$snapshot_list = (new CTableInfo())
	->setId('topology-snapshot-list')
	->setHeader([_('Host'), _('Rule'), _('Topology type'), _('State'), _('Snapshot time'), _('Valid rows'), _('Allowed age'), _('Value not used')]);
foreach ($snapshots['snapshots'] as $snapshot) {
	$ignored = '';
	if ($snapshot['ignored_clock'] !== null) {
		$ignored = ($snapshot['ignored_reason'] === 'future' ? _('later than the server time') : _('older than the snapshot')).', '.$time($snapshot['ignored_clock']);
	}
	$snapshot_list->addRow([
		(new CLink($snapshot['host'], (new CUrl('zabbix.php'))->setArgument('action', 'popup')->setArgument('popup', 'host.edit')->setArgument('hostid', $snapshot['hostid']))),
		// the discovery rule: the form of the rule as the list of discovery rules opens it (zabbix.php?action=popup&popup=lldrule.edit, as lldrule.list.php does); host_discovery.php no longer exists in this tree (task 149 part 5)
		(new CLink($snapshot['rule'], (new CUrl('zabbix.php'))->setArgument('action', 'popup')->setArgument('popup', 'lldrule.edit')->setArgument('context', 'host')->setArgument('itemid', $snapshot['itemid']))),
		CTopologyType::getLabel($snapshot['topology_type']),
		// 2.137: a rule that is not supported shows it with the error of the rule as Zabbix gives it (a text from the network or the server: escaped by the tag), in every state
		$snapshot['not_supported']
			? [$snapshot_state_names[$snapshot['state']], (new CDiv([_('Not supported'), ': ', $snapshot['error']]))->addClass(ZBX_STYLE_RED)]
			: $snapshot_state_names[$snapshot['state']],
		$snapshot['clock'] !== null ? $time($snapshot['clock']) : '–',
		$snapshot['rows_valid'] !== null ? [(string) $snapshot['rows_valid'], $reasons($snapshot)] : '–',
		$snapshot['allowed_age'] !== null ? convertUnitsS($snapshot['allowed_age']) : '–',
		$ignored
	]);
}
$html_page->addItem($snapshot_list);

// the pages of the list (the size of a page is the one of the other lists of the user)
$snapshot_pages = (int) ceil($snapshots['total'] / max(1, $snapshots['page_size']));
if ($snapshot_pages > 1) {
	$pager = [];
	for ($n = 1; $n <= $snapshot_pages; $n++) {
		$link = (clone $snapshot_url)->setArgument('snapshot_page', $n);
		// a page of the list keeps the filter of the row (the URL names every field that is set)
		if ($data['snapshot_state'] !== null) {
			$link->setArgument('filter_snapshot_state', $data['snapshot_state']);
		}
		if ($data['rule_state'] !== null) {
			$link->setArgument('filter_state', $data['rule_state']);
		}
		if ($data['filter']['hosts']) {
			$link->setArgument('filter_hostids', array_column($data['filter']['hosts'], 'id'));
		}
		$pager[] = (new CLink((string) $n, $link))->addClass($n === $snapshots['page'] ? ZBX_STYLE_GREEN : null);
		$pager[] = ' ';
	}
	$html_page->addItem((new CDiv($pager))->addStyle('margin: 4px 0'));
}
