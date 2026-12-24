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

$this->includeJsFile('topologyprototype.list.js.php');

$rule = $data['discovery_rule'];
$form = (new CForm())->setName('topology_prototype');

$table = (new CTableInfo())
	->setHeader([
		(new CColHeader(
			(new CCheckBox('all_prototypes'))->onClick("checkAll('".$form->getName()."', 'all_prototypes', 'topology_prototypeids');")
		))->addClass(ZBX_STYLE_CELL_WIDTH),
		_('Type'),
		_('Discover')
	]);

foreach ($data['topology_prototypes'] as $p) {
	$inherited = bccomp((string) $p['templateid'], '0') != 0;
	$link = new CLink(CTopologyRulePrototype::getTypeLabel((int) $p['type']),
		(new CUrl('zabbix.php'))
			->setArgument('action', 'popup')
			->setArgument('popup', 'topologyprototype.edit')
			->setArgument('context', $data['context'])
			->setArgument('parent_discoveryid', $data['parent_discoveryid'])
			->setArgument('topology_prototypeid', $p['topology_prototypeid'])
	);

	$no_discover = $p['discover'] == CTopologyRulePrototype::NO_DISCOVER;
	$discover = $data['read_only']
		? new CSpan($no_discover ? _('No') : _('Yes'))
		: (new CLink($no_discover ? _('No') : _('Yes')))
			->setAttribute('data-id', $p['topology_prototypeid'])
			->setAttribute('data-discover', $no_discover ? CTopologyRulePrototype::DISCOVER : CTopologyRulePrototype::NO_DISCOVER)
			->addClass('js-discover')
			->addClass(ZBX_STYLE_LINK_ACTION);

	$table->addRow([
		new CCheckBox('topology_prototypeids['.$p['topology_prototypeid'].']', $p['topology_prototypeid']),
		[$inherited ? [(new CSpan(_('Inherited')))->addClass(ZBX_STYLE_GREY), NAME_DELIMITER] : null, $link],
		$discover->addClass($no_discover ? ZBX_STYLE_RED : ZBX_STYLE_GREEN)
	]);
}

$buttons = [];

foreach ([
	'topologyprototype.massdiscover' => [_('Discover'), CTopologyRulePrototype::DISCOVER],
	'topologyprototype.massnodiscover' => [_('Do not discover'), CTopologyRulePrototype::NO_DISCOVER],
	'topologyprototype.massdelete' => [_('Delete'), null]
] as $name => [$label, $value]) {
	$button = (new CSimpleButton($label))
		->addClass(ZBX_STYLE_BTN_ALT)
		->addClass('js-no-chkbxrange')
		->addClass($value === null ? 'js-massdelete' : 'js-massdiscover');

	if ($value !== null) {
		$button->setAttribute('data-discover', $value);
	}

	if ($data['read_only']) {
		$button->setEnabled(false)->setAttribute('data-disabled', true);
	}

	$buttons[$name] = ['content' => $button];
}

$form->addItem([
	$table,
	new CActionButtonList('action', 'topology_prototypeids', $buttons, 'topology_prototypes_'.$data['parent_discoveryid'])
]);

(new CHtmlPage())
	->setTitle(_('Topology prototypes'))
	->setControls(
		(new CTag('nav', true,
			(new CList())->addItem(
				(new CSimpleButton(_('Create topology prototype')))
					->setId('js-create')
					// one prototype of each type: with both there is none to create
					->setEnabled(!$data['read_only'] && count($data['topology_prototypes']) < 2)
			)
		))->setAttribute('aria-label', _('Content controls'))
	)
	->setNavigation(getHostNavigation('topology_prototypes', $rule['hostid'], $rule['itemid']))
	->addItem($form)
	->show();

(new CScriptTag('view.init('.json_encode([
	'context' => $data['context'],
	'parent_discoveryid' => $data['parent_discoveryid'],
	'csrf_token' => $data['csrf_token']
]).');'))
	->setOnDocumentReady()
	->show();
