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

$rule = $data['discovery_rule'];

$edit_url = (new CUrl('zabbix.php'))
	->setArgument('action', 'topologyprototype.edit')
	->setArgument('context', $data['context'])
	->setArgument('parent_discoveryid', $data['parent_discoveryid']);

$form = (new CForm())
	->setName('topology_prototype')
	->setAction((new CUrl('zabbix.php'))->setArgument('action', 'topologyprototype.delete')->getUrl())
	->addItem((new CVar(CSRF_TOKEN_NAME, $data['csrf_token']))->removeId())
	->addItem((new CVar('context', $data['context']))->removeId())
	->addItem((new CVar('parent_discoveryid', $data['parent_discoveryid']))->removeId());

$table = (new CTableInfo())
	->setHeader([
		(new CColHeader(
			(new CCheckBox('all_prototypes'))->onClick("checkAll('".$form->getName()."', 'all_prototypes', 'topology_prototypeids');")
		))->addClass(ZBX_STYLE_CELL_WIDTH),
		_('Kind'),
		_('Source'),
		_('Mapped fields'),
		_('Discover')
	]);

$sources = [
	CTopologyRulePrototype::SOURCE_LLDP => 'LLDP',
	CTopologyRulePrototype::SOURCE_CDP => 'CDP'
];

foreach ($data['topology_prototypes'] as $p) {
	$inherited = bccomp((string) $p['templateid'], '0') != 0;
	$link = new CLink(CTopologyType::getLabel((int) $p['kind']),
		(clone $edit_url)->setArgument('topology_prototypeid', $p['topology_prototypeid'])
	);

	$fields = [];

	foreach ($p['fields'] as $f) {
		$fields[] = $f['name'].' = '.$f['value'];
	}

	if ($p['kind'] == ZBX_TOPOLOGY_TYPE_NEIGHBORS) {
		$source = array_key_exists($p['source'], $sources) ? $sources[$p['source']] : ($p['source_macro'] !== '' ? $p['source_macro'] : '{#SOURCE}');
	}
	else {
		$source = '';
	}

	$table->addRow([
		(new CCheckBox('topology_prototypeids['.$p['topology_prototypeid'].']', $p['topology_prototypeid']))
			->setEnabled(!$inherited),
		[$inherited ? [(new CSpan(_('Inherited')))->addClass(ZBX_STYLE_GREY), NAME_DELIMITER] : null, $link],
		$source,
		$fields ? implode(', ', $fields) : (new CSpan(_('contract macros')))->addClass(ZBX_STYLE_GREY),
		$p['discover'] == CTopologyRulePrototype::DISCOVER
			? (new CSpan(_('Yes')))->addClass(ZBX_STYLE_GREEN)
			: (new CSpan(_('No')))->addClass(ZBX_STYLE_RED)
	]);
}

$buttons = ['topologyprototype.delete' => [
	'name' => 'delete',
	'value' => _('Delete'),
	'confirm_singular' => _('Delete selected topology prototype?'),
	'confirm_plural' => _('Delete selected topology prototypes?'),
	'csrf_token' => $data['csrf_token']
]];

$form->addItem([$table, new CActionButtonList('action', 'topology_prototypeids', [
	'topologyprototype.delete' => ['name' => _('Delete'), 'confirm_singular' => _('Delete selected topology prototype?'), 'csrf_token' => $data['csrf_token']]
], 'topology_prototype')]);

$page = (new CHtmlPage())
	->setTitle(_('Topology prototypes'))
	->setNavigation(getHostNavigation('discoveries', $rule['hostid'], $rule['itemid']));

if ($data['can_create']) {
	// task 214: the kind is chosen here and cannot be changed later (a different kind is a different prototype)
	$page->setControls((new CTag('nav', true, (new CList())
		->addItem(new CRedirectButton(_('Create device prototype'), (clone $edit_url)->setArgument('kind', ZBX_TOPOLOGY_TYPE_DEVICE)))
		->addItem(new CRedirectButton(_('Create port prototype'), (clone $edit_url)->setArgument('kind', ZBX_TOPOLOGY_TYPE_PORTS)))
		->addItem(new CRedirectButton(_('Create neighbor prototype'), (clone $edit_url)->setArgument('kind', ZBX_TOPOLOGY_TYPE_NEIGHBORS)))
	))->setAttribute('aria-label', _('Content controls')));
}

$page->addItem($form)->show();
