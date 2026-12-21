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

$this->includeJsFile('topologyprototype.list.js.php');

$form = (new CForm())->setName('topology_prototype');

$table = (new CTableInfo())
	->setHeader([
		(new CColHeader(
			(new CCheckBox('all_prototypes'))->onClick("checkAll('".$form->getName()."', 'all_prototypes', 'topology_prototypeids');")
		))->addClass(ZBX_STYLE_CELL_WIDTH),
		_('Sections'),
		_('Source'),
		_('Mapped fields'),
		_('Discover')
	]);

$sources = [
	CTopologyRulePrototype::SOURCE_LLDP => 'LLDP',
	CTopologyRulePrototype::SOURCE_CDP => 'CDP',
	CTopologyRulePrototype::SOURCE_MNDP => 'MNDP'
];

foreach ($data['topology_prototypes'] as $p) {
	$inherited = bccomp((string) $p['templateid'], '0') != 0;
	$link = new CLink(CTopologySection::sectionsLabel(array_column($p['sections'], 'section')),
		(new CUrl('zabbix.php'))
			->setArgument('action', 'popup')
			->setArgument('popup', 'topologyprototype.edit')
			->setArgument('context', $data['context'])
			->setArgument('parent_discoveryid', $data['parent_discoveryid'])
			->setArgument('topology_prototypeid', $p['topology_prototypeid'])
	);

	$fields = [];
	$source = '';
	$sections = array_column($p['sections'], null, 'section');

	// the mapped fields of every section; with several sections a line per section, named
	foreach ([ZBX_TOPOLOGY_SECTION_DEVICE, ZBX_TOPOLOGY_SECTION_PORT, ZBX_TOPOLOGY_SECTION_NEIGHBOR] as $section) {
		if (!array_key_exists($section, $sections) || !$sections[$section]['fields']) {
			continue;
		}

		$mapped = [];

		foreach ($sections[$section]['fields'] as $f) {
			$mapped[] = $f['name'].' = '.$f['value'];
		}

		$fields[] = new CDiv((count($sections) > 1 ? CTopologySection::getLabel($section).': ' : '').implode(', ', $mapped));
	}

	if (array_key_exists(ZBX_TOPOLOGY_SECTION_NEIGHBOR, $sections)) {
		$neighbor = $sections[ZBX_TOPOLOGY_SECTION_NEIGHBOR];
		$source = array_key_exists($neighbor['source'], $sources) ? $sources[$neighbor['source']]
			: ($neighbor['source_macro'] !== '' ? $neighbor['source_macro'] : '{#SOURCE}');
	}

	$table->addRow([
		(new CCheckBox('topology_prototypeids['.$p['topology_prototypeid'].']', $p['topology_prototypeid']))
			->setEnabled(!$inherited && !$data['read_only']),
		[$inherited ? [(new CSpan(_('Inherited')))->addClass(ZBX_STYLE_GREY), NAME_DELIMITER] : null, $link],
		$source,
		$fields ?: (new CSpan(_('contract macros')))->addClass(ZBX_STYLE_GREY),
		$p['discover'] == CTopologyRulePrototype::DISCOVER
			? (new CSpan(_('Yes')))->addClass(ZBX_STYLE_GREEN)
			: (new CSpan(_('No')))->addClass(ZBX_STYLE_RED)
	]);
}

$form->addItem($table);

if (!$data['read_only']) {
	$form->addItem(new CActionButtonList('action', 'topology_prototypeids', [
		'topologyprototype.massdelete' => [
			'content' => (new CSimpleButton(_('Delete')))
				->addClass(ZBX_STYLE_BTN_ALT)
				->addClass('js-no-chkbxrange')
				->addClass('js-massdelete')
		]
	], 'topology_prototypes_'.$data['parent_discoveryid']));
}

$page = (new CHtmlPage())
	->setTitle(_('Topology prototypes'))
	->setNavigation(getHostNavigation('topology_prototypes', $rule['hostid'], $rule['itemid']));

if ($data['can_create']) {
	$page->setControls((new CTag('nav', true, (new CList())
		->addItem((new CSimpleButton(_('Create topology prototype')))->setId('js-create'))
	))->setAttribute('aria-label', _('Content controls')));
}

if ($data['has_the_one']) {
	$page->addItem((new CDiv(_('A discovery rule has one topology prototype.')))->addClass(ZBX_STYLE_GREY));
}

$page->addItem($form)->show();

(new CScriptTag('view.init('.json_encode([
	'context' => $data['context'],
	'parent_discoveryid' => $data['parent_discoveryid'],
	'csrf_token' => $data['csrf_token']
]).');'))
	->setOnDocumentReady()
	->show();
