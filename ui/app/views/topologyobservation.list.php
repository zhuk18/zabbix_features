<?php declare(strict_types = 0);
/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**
** This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
** without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
** See the GNU Affero General Public License for more details.
**
** You should have received a copy of the GNU Affero General Public License along with this program.
** If not, see <https://www.gnu.org/licenses/>.
**/


/**
 * @var CView $this
 * @var array $data
 */

$host = $data['host'];
$filter = $data['filter'];

$url = (new CUrl('zabbix.php'))->setArgument('action', 'topologyobservation.list')->setArgument('hostid', $host['hostid']);

$filter_form = (new CFilter())
	->setResetUrl($url)
	->addVar('action', 'topologyobservation.list')
	->addVar('hostid', $host['hostid'])
	->addFilterTab(_('Filter'), [
		(new CFormGrid())
			->addItem([new CLabel(_('Name'), 'filter_name'), new CFormField((new CTextBox('filter_name', $filter['name']))->setWidth(ZBX_TEXTAREA_FILTER_STANDARD_WIDTH))])
			->addItem([new CLabel(_('Kind'), 'filter_kind'), new CFormField((new CSelect('filter_kind'))->setId('filter_kind')->setValue($filter['kind'])->addOptions(CSelect::createOptionsFromArray([
				-1 => _('all'), ZBX_TOPOLOGY_TYPE_NEIGHBORS => _('Neighbors'), ZBX_TOPOLOGY_TYPE_PORTS => _('Ports'), ZBX_TOPOLOGY_TYPE_DEVICE => _('Device')
			])))])
			->addItem([new CLabel(_('Status'), 'filter_status'), new CFormField((new CSelect('filter_status'))->setId('filter_status')->setValue($filter['status'])->addOptions(CSelect::createOptionsFromArray([
				-1 => _('all'), CTopologyObservationRow::STATUS_CURRENT => _('Current'), CTopologyObservationRow::STATUS_LOST => _('Lost')
			])))])
			->addItem([new CLabel(_('State'), 'filter_disabled'), new CFormField((new CSelect('filter_disabled'))->setId('filter_disabled')->setValue($filter['disabled'])->addOptions(CSelect::createOptionsFromArray([
				-1 => _('all'), 0 => _('Enabled'), 1 => _('Disabled')
			])))])
	]);

$form = (new CForm())
	->setName('topology_observations')
	->setAction((new CUrl('zabbix.php'))->setArgument('action', 'topologyobservation.list')->getUrl())
	->addItem((new CVar(CSRF_TOKEN_NAME, $data['csrf_token']))->removeId())
	->addItem((new CVar('hostid', $host['hostid']))->removeId());

$table = (new CTableInfo())->setHeader([
	(new CColHeader((new CCheckBox('all_rows'))->onClick("checkAll('topology_observations', 'all_rows', 'rowids');")))->addClass(ZBX_STYLE_CELL_WIDTH),
	_('Name'), _('Kind'), _('Discovery rule'), _('Status'), _('Last seen'), _('Result'), _('State')
]);

$outcomes = ['applied' => _('Applied'), 'device_only' => _('Device only'), 'shadowed' => _('Shadowed'), 'conflict' => _('Conflict'), 'ambiguous' => _('Ambiguous'),
	'old_snapshot' => _('Old snapshot'), 'local_port_unresolved' => _('Local port unresolved'), 'port_limit' => _('Port limit'),
	'duplicate_claim' => _('Duplicate claim')
];
$row_names = array_column($data['observations'], 'name', 'topo_lld_rowid');
$reasons = ['port_unmatched' => _('port not matched'), 'port_shared_id' => _('port id shared'), 'lag_ambiguous' => _('LAG ambiguous'), 'lldp_cdp_ports_differ' => _('LLDP and CDP ports differ'),
	'manual' => _('manual'), 'fdb_mac_only' => _('MAC only')
];

foreach ($data['observations'] as $o) {
	$lost = $o['status'] == CTopologyObservationRow::STATUS_LOST;
	$status = $lost
		? (new CSpan(_('Lost')))->addClass(ZBX_STYLE_ORANGE)
		: (new CSpan(_('Current')))->addClass(ZBX_STYLE_GREEN);

	if ($lost && $o['ts_delete'] > 0) {
		$status = [$status, ' ', (new CSpan(_s('deleted in %1$s', zbx_date2age(time(), (int) $o['ts_delete']))))->addClass(ZBX_STYLE_GREY)];
	}

	$result = '';

	if (!empty($o['result']) && !$lost) {
		$result = $outcomes[$o['result']['outcome']] ?? $o['result']['outcome'];

		// task 214: the second row of a claim has a result of its own, with the row that holds the claim
		if ($o['result']['outcome'] === 'duplicate_claim') {
			$holder = $o['result']['claim_row_id'] ?? '';
			$result = $holder !== '' ? _s('Duplicate of %1$s', $row_names[$holder] ?? '#'.$holder) : _('Duplicate claim');
		}

		if (($o['result']['link_precision'] ?? '') !== '') {
			$result .= ', '._s('%1$s level', $o['result']['link_precision']);
		}

		if (($o['result']['far_port_reason'] ?? '') !== '') {
			$result .= ' ('.($reasons[$o['result']['far_port_reason']] ?? $o['result']['far_port_reason']).')';
		}
	}
	elseif (!$lost) {
		$result = (new CSpan(_('no result yet')))->addClass(ZBX_STYLE_GREY);
	}

	$table->addRow([
		new CCheckBox('rowids['.$o['topo_lld_rowid'].']', $o['topo_lld_rowid']),
		$o['name'],
		CTopologyType::getLabel((int) $o['kind']),
		$data['rules'][$o['itemid']]['name'] ?? $o['itemid'],
		$status,
		$o['last_seen'] > 0 ? zbx_date2str(DATE_TIME_FORMAT_SECONDS, (int) $o['last_seen']) : '',
		$result,
		$o['disabled'] == 1 ? (new CSpan(_('Disabled')))->addClass(ZBX_STYLE_RED) : (new CSpan(_('Enabled')))->addClass(ZBX_STYLE_GREEN)
	]);
}

if ($data['can_update']) {
	$form->addItem([$table, new CActionButtonList('action', 'rowids', [
		'topologyobservation.disable' => ['name' => _('Disable'), 'confirm_singular' => _('Disable selected topology observation? The run will ignore it.'),
		'confirm_plural' => _('Disable selected topology observations? The run will ignore them.'), 'csrf_token' => $data['csrf_token']],
	'topologyobservation.enable' => ['name' => _('Enable'), 'csrf_token' => $data['csrf_token']]
	], 'topology_observations')]);
}
else {
	$form->addItem($table);
}

(new CHtmlPage())
	->setTitle(_('Topology observations'))
	->setNavigation(getHostNavigation('topology_observations', $host['hostid']))
	->addItem($filter_form)
	->addItem($form)
	->show();
