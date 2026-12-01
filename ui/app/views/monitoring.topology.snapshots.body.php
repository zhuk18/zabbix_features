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

// the filter of the host (kept in the profile of the user; Reset deletes it)
$html_page->addItem((new CFilter())
	->setResetUrl($snapshots_url)
	->setProfile('web.topology.snapshots.filter')
	->setActiveTab(1)
	->addFilterTab(_('Filter'), [
		(new CFormList())->addRow(new CLabel(_('Host'), 'filter_hostids__ms'),
			(new CMultiSelect([
				'name' => 'filter_hostids[]',
				'object_name' => 'hosts',
				'multiple' => false,
				'data' => $data['filter']['hosts'],
				'popup' => ['parameters' => [
					'srctbl' => 'hosts', 'srcfld1' => 'hostid', 'dstfrm' => 'zbx_filter', 'dstfld1' => 'filter_hostids_', 'real_hosts' => 1
				]]
			]))->setWidth(ZBX_TEXTAREA_FILTER_STANDARD_WIDTH)
		)
	])
	->addVar('action', 'topology.view')
	->addVar('view', CControllerTopologyView::VIEW_SNAPSHOTS));

// ---- the snapshots (2.104; FR-C V-18 item 3, V-26 since 0.69) ----
// One row for each topology rule of a host (disabled ones too): the state of its snapshot is computed when the list is read, with the allowed age of the rule. The host filter of the list above
// applies; the state is chosen with the links.
$snapshot_state_names = ['fresh' => _('Fresh'), 'old' => _('Old'), 'not_used' => _('Not used'), 'none' => _('None')];
$snapshot_url = clone $snapshots_url;      // 2.140: the links of the list lead to the Snapshots view (the moved code named the last run view)
$state_links = [(new CLink(_('All'), $data['snapshot_state'] === null ? null : (clone $snapshot_url)))->addClass($data['snapshot_state'] === null ? ZBX_STYLE_GREEN : null)];
foreach ($snapshot_state_names as $state => $name) {
	$state_links[] = ' ';
	$state_links[] = (new CLink($name, (clone $snapshot_url)->setArgument('filter_snapshot_state', $state)))->addClass($data['snapshot_state'] === $state ? ZBX_STYLE_GREEN : null);
}
// 2.137 (FR-C V-18 item 3): the filter "Not supported": the rules that Zabbix keeps as not supported (the empty graph links here)
$state_links[] = ' ';
$state_links[] = (new CLink(_('Not supported'), (clone $snapshot_url)->setArgument('filter_snapshot_unsupported', '1')))->addClass($data['snapshot_unsupported'] ? ZBX_STYLE_GREEN : null);
$html_page->addItem([new CTag('h4', true, _('Snapshots')), (new CDiv($state_links))->addStyle('margin: 4px 0')]);

$snapshots = $data['snapshots'];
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
		$snapshot['rows_valid'] !== null ? (string) $snapshot['rows_valid'] : '–',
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
		if ($data['snapshot_state'] !== null) {
			$link->setArgument('filter_snapshot_state', $data['snapshot_state']);
		}
		if ($data['snapshot_unsupported']) {
			$link->setArgument('filter_snapshot_unsupported', '1');
		}
		$pager[] = (new CLink((string) $n, $link))->addClass($n === $snapshots['page'] ? ZBX_STYLE_GREEN : null);
		$pager[] = ' ';
	}
	$html_page->addItem((new CDiv($pager))->addStyle('margin: 4px 0'));
}
