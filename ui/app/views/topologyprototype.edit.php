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

$p = $data['prototype'];
$rule = $data['discovery_rule'];
$locked = $data['inherited'];

$form = (new CForm())
	->setName('topology_prototype_form')
	->setAction((new CUrl('zabbix.php'))->setArgument('action', 'topologyprototype.save')->getUrl())
	->addItem((new CVar(CSRF_TOKEN_NAME, $data['csrf_token']))->removeId())
	->addItem((new CVar('context', $data['context']))->removeId())
	->addItem((new CVar('parent_discoveryid', $data['parent_discoveryid']))->removeId());

if ($p['topology_prototypeid']) {
	$form->addItem((new CVar('topology_prototypeid', $p['topology_prototypeid']))->removeId());
}

$kind_url = (new CUrl('zabbix.php'))
	->setArgument('action', 'topologyprototype.edit')
	->setArgument('context', $data['context'])
	->setArgument('parent_discoveryid', $data['parent_discoveryid']);

if ($p['topology_prototypeid']) {
	$kind_url->setArgument('topology_prototypeid', $p['topology_prototypeid']);
}

$kind = (new CSelect('kind'))
	->setValue($p['kind'])
	->setId('kind')
	->setDisabled($locked)
	->addOptions(CSelect::createOptionsFromArray([
		ZBX_TOPOLOGY_TYPE_NEIGHBORS => CTopologyType::getLabel(ZBX_TOPOLOGY_TYPE_NEIGHBORS),
		ZBX_TOPOLOGY_TYPE_PORTS => CTopologyType::getLabel(ZBX_TOPOLOGY_TYPE_PORTS),
		ZBX_TOPOLOGY_TYPE_DEVICE => CTopologyType::getLabel(ZBX_TOPOLOGY_TYPE_DEVICE)
	]))
	->setAttribute('onchange', "window.location.href = '".$kind_url->getUrl()."&kind=' + this.value;");

$list = (new CFormList())
	->addRow(_('Discovery rule'), $rule['name'])
	->addRow(new CLabel(_('Kind'), 'kind'), $kind);

if ($p['kind'] == ZBX_TOPOLOGY_TYPE_NEIGHBORS) {
	$list
		->addRow(new CLabel(_('Source'), 'source'),
			(new CSelect('source'))
				->setValue($p['source'])
				->setId('source')
				->setDisabled($locked)
				->addOptions(CSelect::createOptionsFromArray([
					CTopologyRulePrototype::SOURCE_LLDP => 'LLDP',
					CTopologyRulePrototype::SOURCE_CDP => 'CDP',
					CTopologyRulePrototype::SOURCE_MACRO => _('From a macro')
				]))
		)
		->addRow(new CLabel(_('Source macro'), 'source_macro'),
			(new CTextBox('source_macro', $p['source_macro']))
				->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
				->setAttribute('placeholder', '{#SOURCE}')
				->setEnabled(!$locked)
		);
}

foreach ($data['contract_fields'] as $macro) {
	$list->addRow(new CLabel($macro, 'field_'.md5($macro)),
		(new CTextBox('field['.$macro.']', $data['values'][$macro] ?? ''))
			->setId('field_'.md5($macro))
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setAttribute('placeholder', $macro)
			->setEnabled(!$locked)
			->setAttribute('maxlength', 2048)
	);
}

$list
	->addRow(new CLabel(_('Observation name'), 'name_template'),
		(new CTextBox('name_template', $p['name_template']))
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setAttribute('placeholder', _('Default of the kind'))
			->setAttribute('maxlength', 255)
			->setEnabled(!$locked)
	)
	->addRow(new CLabel(_('Observation key'), 'key_template'),
		(new CTextBox('key_template', $p['key_template']))
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setAttribute('placeholder', _('Default of the kind'))
			->setAttribute('maxlength', 255)
			->setEnabled(!$locked)
	);

$list->addRow(_('Discover'),
	(new CCheckBox('discover', CTopologyRulePrototype::DISCOVER))
		->setUncheckedValue(CTopologyRulePrototype::NO_DISCOVER)
		->setChecked($p['discover'] == CTopologyRulePrototype::DISCOVER)
);

$tab = (new CTabView())->addTab('topology_prototype_tab', _('Topology prototype'), $list);

$cancel = new CRedirectButton(_('Cancel'), (new CUrl('zabbix.php'))
	->setArgument('action', 'topologyprototype.list')
	->setArgument('context', $data['context'])
	->setArgument('parent_discoveryid', $data['parent_discoveryid'])
);

$tab->setFooter(makeFormFooter(new CSubmitButton($p['topology_prototypeid'] ? _('Update') : _('Add'), 'save', 1), [$cancel]));

$page = (new CHtmlPage())
	->setTitle($p['topology_prototypeid'] ? _('Topology prototype') : _('New topology prototype'))
	->setNavigation(getHostNavigation('discoveries', $rule['hostid'], $rule['itemid']));

if ($data['blocked']) {
	$page->addItem(makeMessageBox(ZBX_STYLE_MSG_WARNING, [[
		'message' => _s('The discovery rule has the Topology type "%1$s": set it to "None" before saving a topology prototype.',
			CTopologyType::getLabel((int) $rule['topology_type'])
		)
	]]));
}

$page->addItem($form->addItem($tab))->show();
