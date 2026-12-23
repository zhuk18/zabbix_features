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

$this->addJsFile('multiselect.js');

$filter = $data['filter'];

$url = (new CUrl('zabbix.php'))->setArgument('action', 'topologyobservation.list');

foreach (['deviceid', 'portid'] as $name) {
	if ($filter[$name] !== null) {
		$url->setArgument($name, $filter[$name]);
	}
}

$type_names = [ZBX_TOPOLOGY_SECTION_DEVICE => _('Device'), ZBX_TOPOLOGY_SECTION_PORT => _('Port'), ZBX_TOPOLOGY_SECTION_NEIGHBOR => _('Neighbor')];
$outcome_names = CTopologyObservationText::outcomes();

$check_options = static fn (array $labels, array $checked): array => array_map(static fn ($value, string $label): array => [
	'label' => $label, 'value' => (string) $value, 'checked' => in_array((string) $value, array_map('strval', $checked), true)
], array_keys($labels), $labels);

$result_labels = [];

foreach (CTopologyGets::OBSERVATION_OUTCOMES as $name => $number) {
	$result_labels[$number] = $outcome_names[$name];
}

$result_labels['none'] = _('No result');

$multiselect = static fn (string $field, string $object, array $selected, array $parameters): CMultiSelect => (new CMultiSelect([
	'name' => 'filter_'.$field.'[]',
	'object_name' => $object,
	'data' => $selected,
	'popup' => ['parameters' => $parameters + ['dstfrm' => CFilter::FORM_NAME, 'dstfld1' => 'filter_'.$field.'_']]
]))->setWidth(ZBX_TEXTAREA_FILTER_STANDARD_WIDTH);

$left = (new CFormGrid())
	->addClass(CFormGrid::ZBX_STYLE_FORM_GRID_LABEL_WIDTH_TRUE)
	->addItem([new CLabel(_('Host groups'), 'filter_groupids__ms'), new CFormField($multiselect('groupids', 'hostGroup', $data['filter_groups'],
		['srctbl' => 'host_groups', 'srcfld1' => 'groupid', 'with_hosts' => true, 'enrich_parent_groups' => true]))])
	->addItem([new CLabel(_('Hosts'), 'filter_hostids__ms'), new CFormField($multiselect('hostids', 'hosts', $data['filter_hosts'],
		['srctbl' => 'hosts', 'srcfld1' => 'hostid']))])
	->addItem([new CLabel(_('Discovery rule'), 'filter_rule'), new CFormField((new CTextBox('filter_rule', $filter['rule']))->setWidth(ZBX_TEXTAREA_FILTER_STANDARD_WIDTH))])
	->addItem([new CLabel(_('Type')), new CFormField((new CCheckBoxList('filter_sections'))->setOptions($check_options($type_names, $filter['sections'])))])
	->addItem([new CLabel(_('Neighbor'), 'filter_neighbor'), new CFormField((new CTextBox('filter_neighbor', $filter['neighbor']))->setWidth(ZBX_TEXTAREA_FILTER_STANDARD_WIDTH))]);

$right = (new CFormGrid())
	->addClass(CFormGrid::ZBX_STYLE_FORM_GRID_LABEL_WIDTH_TRUE)
	->addItem([new CLabel(_('Result')), new CFormField((new CCheckBoxList('filter_outcomes'))->setOptions($check_options($result_labels, $filter['outcomes']))->setColumns(2))])
	->addItem([new CLabel(_('Status'), 'filter_status'), new CFormField((new CSelect('filter_status'))->setId('filter_status')->setValue($filter['status'])->addOptions(CSelect::createOptionsFromArray([
		-1 => _('all'), CTopologyObservationRow::STATUS_CURRENT => _('Current'), CTopologyObservationRow::STATUS_LOST => _('Lost')
	])))])
	->addItem([new CLabel(_('State'), 'filter_disabled'), new CFormField((new CSelect('filter_disabled'))->setId('filter_disabled')->setValue($filter['disabled'])->addOptions(CSelect::createOptionsFromArray([
		-1 => _('all'), 0 => _('Enabled'), 1 => _('Disabled')
	])))]);

$filter_form = (new CFilter())
	->setResetUrl((clone $url)->removeArgument('deviceid')->removeArgument('portid'))
	->setProfile('web.topology.observations.filter')
	->setActiveTab($data['active_tab'])
	->addFormItem((new CVar('action', 'topologyobservation.list'))->removeId())
	->addFilterTab(_('Filter'), [$left, $right]);

foreach (['deviceid', 'portid'] as $name) {
	if ($filter[$name] !== null) {
		$filter_form->addFormItem((new CVar($name, $filter[$name]))->removeId());
	}
}

// the two filters without a field
$chips = [];

foreach (['deviceid' => _('Device'), 'portid' => _('Port')] as $name => $label) {
	if ($filter[$name] !== null) {
		$chips[] = new CSpan([$label.': ', (string) $data['filter_names'][$name], ' ', new CLink(_('clear'), (clone $url)->removeArgument($name))]);
		$chips[] = ' ';
	}
}

$form = (new CForm())
	->setName('topology_observations')
	->setAction((clone $url)->getUrl())
	->addItem((new CVar(CSRF_TOKEN_NAME, $data['csrf_token']))->removeId());

foreach (['deviceid', 'portid'] as $name) {
	if ($filter[$name] !== null) {
		$form->addItem((new CVar($name, $filter[$name]))->removeId());
	}
}

$sorting = static fn (string $label, string $field) => make_sorting_header($label, $field, $data['sort'], $data['sortorder'], $url->getUrl());

$table = (new CTableInfo())
	->setHeader([
		(new CColHeader((new CCheckBox('all_rows'))->onClick("checkAll('topology_observations', 'all_rows', 'rowids');")))->addClass(ZBX_STYLE_CELL_WIDTH),
		$sorting(_('Host'), 'host'), $sorting(_('Discovery rule'), 'rule'), $sorting(_('Type'), 'section'), _('Local port'), _('Neighbor'), _('Result'), _('Status'),
		$sorting(_('Last seen'), 'last_seen'), _('State')
	])
	->setPageNavigation($data['paging']);

foreach ($data['rows'] as $row) {
	$lost = $row['status'] == CTopologyObservationRow::STATUS_LOST;
	$values = $row['values'];
	$observation = $row['observation'];
	$is_neighbor = $row['section'] == ZBX_TOPOLOGY_SECTION_NEIGHBOR;

	// all of these values came from the network: the tags escape them
	$local_port = '';
	$neighbor = '';

	if ($is_neighbor) {
		$local_port = (string) ($observation['local_port']['name'] ?? $values['loc_port_desc'] ?? $values['loc_port_id'] ?? '');
		$attrs = $observation['remote_attrs'] ?? $values;
		$neighbor_name = (string) ($observation['remote_device']['name'] ?? '');

		if ($neighbor_name === '') {
			$neighbor_name = implode(' ', array_filter([
				$attrs['rem_sysname'] ?? null, $attrs['rem_chassis'] ?? null, $attrs['rem_mgmt_ip'] ?? null
			], static fn ($part): bool => $part !== null && $part !== ''));
		}

		// the Device as a link when the user may see it (the API leaves its id out otherwise): the rows about it
		$deviceid = $row['result']['device_id'] ?? '';
		$neighbor = $deviceid !== ''
			? new CLink($neighbor_name !== '' ? $neighbor_name : '#'.$deviceid, (new CUrl('zabbix.php'))
				->setArgument('action', 'topologyobservation.list')
				->setArgument('filter_set', 1)
				->setArgument('deviceid', $deviceid))
			: $neighbor_name;
	}
	elseif ($row['section'] == ZBX_TOPOLOGY_SECTION_PORT) {
		$local_port = (string) ($values['name'] ?? '');
	}

	// the result: of a Neighbor row only (a Port and a Device row have none)
	$result = '—';

	if ($is_neighbor) {
		if ($lost) {
			$result = (new CSpan(_('Lost')))->addClass(ZBX_STYLE_GREY);
		}
		elseif (!empty($row['result'])) {
			$outcome = $row['result']['outcome'];
			$label = $outcome === 'duplicate_claim' && $row['claim_name'] !== ''
				? _s('Duplicate of %1$s', $row['claim_name'])
				: ($outcome_names[$outcome] ?? $outcome);
			$reason = $observation !== null ? CTopologyObservationText::reason($observation, is_string($neighbor) ? $neighbor : $neighbor_name) : '';
			$result = [$label, $reason !== '' ? (new CDiv($reason))->addClass(ZBX_STYLE_GREY) : null];
		}
		else {
			$state = $row['disabled'] == 1 ? _('Disabled')
				: ($row['host_status'] != HOST_STATUS_MONITORED ? _('Host disabled')
				: ($row['rule_status'] != ITEM_STATUS_ACTIVE ? _('Rule disabled') : _('Not processed yet')));
			$result = (new CSpan($state))->addClass(ZBX_STYLE_GREY);
		}
	}

	$status = $lost
		? (new CSpan(_('Lost')))->addClass(ZBX_STYLE_ORANGE)
		: (new CSpan(_('Current')))->addClass(ZBX_STYLE_GREEN);

	if ($lost && $row['ts_delete'] > 0) {
		$status = [$status, ' ', (new CSpan(_s('deleted in %1$s', zbx_date2age(time(), (int) $row['ts_delete']))))->addClass(ZBX_STYLE_GREY)];
	}

	$table->addRow([
		new CCheckBox('rowids['.$row['topo_lld_rowid'].']', $row['topo_lld_rowid']),
		(new CLinkAction($row['host']))->setMenuPopup(CMenuPopupHelper::getHost($row['hostid'])),
		$row['rule'],
		$type_names[$row['section']] ?? $row['section'],
		$local_port,
		$neighbor,
		$result,
		$status,
		$row['last_seen'] > 0 ? zbx_date2str(DATE_TIME_FORMAT_SECONDS, (int) $row['last_seen']) : '',
		$row['disabled'] == 1 ? (new CSpan(_('Disabled')))->addClass(ZBX_STYLE_RED) : (new CSpan(_('Enabled')))->addClass(ZBX_STYLE_GREEN)
	]);
}

if ($data['can_update']) {
	$confirm = _('The next run will ignore the selected rows. Existing links stay; to remove a link, use Delete link on the topology page.');
	$form->addItem([$table, new CActionButtonList('action', 'rowids', [
		'topologyobservation.disable' => ['name' => _('Disable'), 'confirm_singular' => $confirm, 'confirm_plural' => $confirm, 'csrf_token' => $data['csrf_token']],
		'topologyobservation.enable' => ['name' => _('Enable'), 'csrf_token' => $data['csrf_token']]
	], 'topology_observations')]);
}
else {
	$form->addItem($table);
}

$page = (new CHtmlPage())->setTitle(_('Topology observations'));

// with exactly one host in the filter, the host navigation, as the list of items
if (count($filter['hostids']) == 1) {
	$page->setNavigation(getHostNavigation('topology_observations', $filter['hostids'][0]));
}

$page->addItem($filter_form);

if ($chips) {
	$page->addItem(new CDiv($chips));
}

$page->addItem($form)->show();
