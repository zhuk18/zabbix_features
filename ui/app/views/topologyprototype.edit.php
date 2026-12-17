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
 * The modal window of a topology prototype (task 210, task 221).
 *
 * @var CView $this
 * @var array $data
 */

$p = $data['prototype'];
$locked = $data['inherited'];
$new = $p['topology_prototypeid'] == 0;
$names = [
	ZBX_TOPOLOGY_TYPE_DEVICE => _('Device'),
	ZBX_TOPOLOGY_TYPE_PORTS => _('Port'),
	ZBX_TOPOLOGY_TYPE_NEIGHBORS => _('Neighbor')
];

$form = (new CForm())
	->addItem((new CVar(CSRF_TOKEN_NAME, $data['csrf_token']))->removeId())
	->setId('topology-prototype-form')
	->setName('topology_prototype_form')
	->addItem((new CSubmitButton())->addClass(ZBX_STYLE_FORM_SUBMIT_HIDDEN))
	->addItem((new CVar('context', $data['context']))->removeId())
	->addItem((new CVar('parent_discoveryid', $data['parent_discoveryid']))->removeId());

if (!$new) {
	$form->addItem((new CVar('topology_prototypeid', $p['topology_prototypeid']))->removeId());
}

$grid = (new CFormGrid())->addItem([new CLabel(_('Discovery rule')), new CFormField($data['discovery_rule']['name'])]);

if ($new) {
	$grid->addItem([
		new CLabel(_('Type'), 'label-kind'),
		new CFormField((new CSelect('kind'))
			->setId('kind')
			->setFocusableElementId('label-kind')
			->setValue($p['kind'])
			->addOptions(CSelect::createOptionsFromArray($names))
		)
	]);
}
else {
	$grid->addItem([new CLabel(_('Type')), new CFormField([$names[$p['kind']], (new CVar('kind', $p['kind']))->removeId()])]);
}

// a row of one type is shown, and its input sent, only while that type is chosen
$add = static function (CFormGrid $grid, array $kinds, CTag $label, CTag $input) use ($p): void {
	$shown = in_array((int) $p['kind'], $kinds);
	$field = new CFormField($input);

	foreach ([$label, $field] as $element) {
		$element->setAttribute('data-kinds', implode(' ', $kinds));
		$element->addClass('js-kind');

		if (!$shown) {
			$element->addClass(ZBX_STYLE_DISPLAY_NONE);
		}
	}

	$grid->addItem([$label, $field]);
};

$neighbors = [ZBX_TOPOLOGY_TYPE_NEIGHBORS];
$is_neighbor = $p['kind'] == ZBX_TOPOLOGY_TYPE_NEIGHBORS;

if ($new || $is_neighbor) {
	$add($grid, $neighbors, new CLabel(_('Source'), 'label-source'),
		(new CSelect('source'))
			->setId('source')
			->setFocusableElementId('label-source')
			->setValue($p['source'])
			->setDisabled($locked || !$is_neighbor)
			->addOptions(CSelect::createOptionsFromArray([
				CTopologyRulePrototype::SOURCE_LLDP => 'LLDP',
				CTopologyRulePrototype::SOURCE_CDP => 'CDP',
				CTopologyRulePrototype::SOURCE_MACRO => _('From a macro')
			]))
	);
	$add($grid, $neighbors, new CLabel(_('Source macro'), 'source_macro'),
		(new CTextBox('source_macro', $p['source_macro']))
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setAttribute('placeholder', '{#SOURCE}')
			->setEnabled(!$locked && $is_neighbor)
	);
}

foreach ($data['contract_fields'] as $kind => $macros) {
	if (!$new && $kind != $p['kind']) {
		continue;
	}

	foreach ($macros as $macro) {
		$id = 'field_'.$kind.'_'.md5($macro);

		$add($grid, [(int) $kind], new CLabel($macro, $id),
			(new CTextBox('field['.$macro.']', $kind == $p['kind'] ? ($data['values'][$macro] ?? '') : ''))
				->setId($id)
				->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
				->setAttribute('placeholder', $macro)
				->setAttribute('maxlength', 2048)
				->setEnabled(!$locked && $kind == $p['kind'])
		);
	}
}

$grid
	->addItem([
		new CLabel(_('Observation name'), 'name_template'),
		new CFormField((new CTextBox('name_template', $p['name_template']))
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setAttribute('placeholder', _('Default of the type'))
			->setAttribute('maxlength', 255)
			->setEnabled(!$locked)
		)
	])
	->addItem([
		new CLabel(_('Observation key'), 'key_template'),
		new CFormField((new CTextBox('key_template', $p['key_template']))
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setAttribute('placeholder', _('Default of the type'))
			->setAttribute('maxlength', 255)
			->setEnabled(!$locked)
		)
	])
	->addItem([
		new CLabel(_('Discover'), 'discover'),
		new CFormField((new CCheckBox('discover', CTopologyRulePrototype::DISCOVER))
			->setUncheckedValue(CTopologyRulePrototype::NO_DISCOVER)
			->setChecked($p['discover'] == CTopologyRulePrototype::DISCOVER)
		)
	]);

$form->addItem($grid);

$buttons = [
	[
		'title' => $new ? _('Add') : _('Update'),
		'class' => 'js-submit',
		'keepOpen' => true,
		'isSubmit' => true,
		'action' => 'topology_prototype_edit_popup.submit();'
	]
];

if (!$new && !$locked) {
	$buttons[] = [
		'title' => _('Delete'),
		'confirmation' => _('Delete topology prototype?'),
		'class' => ZBX_STYLE_BTN_ALT.' js-delete',
		'keepOpen' => true,
		'isSubmit' => false,
		'action' => 'topology_prototype_edit_popup.delete();'
	];
}

$output = [
	'header' => $new ? _('New topology prototype') : _('Topology prototype'),
	'body' => $form->toString(),
	'script_inline' => getPagePostJs().$this->readJsFile('topologyprototype.edit.js.php').
		'topology_prototype_edit_popup.init();',
	'buttons' => $buttons,
	'dialogue_class' => 'modal-popup-medium'
];

if ($data['user']['debug_mode'] == GROUP_DEBUG_MODE_ENABLED) {
	CProfiler::getInstance()->stop();
	$output['debug'] = CProfiler::getInstance()->make()->toString();
}

echo json_encode($output);
