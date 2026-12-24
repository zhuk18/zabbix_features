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
 * The modal window of a topology prototype.
 *
 * @var CView $this
 * @var array $data
 */

$p = $data['prototype'];
$new = $p['topology_prototypeid'] == 0;
// what comes from the rows of the rule
$help = [
	CTopologyRulePrototype::TYPE_DEVICE => _('From the rows of the rule: the device of the host and its ports.'),
	CTopologyRulePrototype::TYPE_LINK => _('From the rows of the rule: discovered links, each one my port and my neighbor.')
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

if ($new) {
	$type_field = (new CRadioButtonList('type', (int) $p['type']))->setModern(true);

	foreach ($data['types'] as $type) {
		$type_field->addValue(CTopologyRulePrototype::getTypeLabel($type), $type);
	}
}
else {
	$type_field = CTopologyRulePrototype::getTypeLabel((int) $p['type']);
}

$help_lines = [];

foreach ($help as $type => $text) {
	$line = (new CDiv($text))->addClass(ZBX_STYLE_GREY)->addClass('js-type-help')->setAttribute('data-type', $type);

	if ($type != $p['type']) {
		$line->addClass(ZBX_STYLE_DISPLAY_NONE);
	}

	$help_lines[] = $line;
}

$form->addItem((new CFormGrid())
	->addItem([new CLabel(_('Type'), $new ? 'type' : null), new CFormField([$type_field, $help_lines])])
	->addItem([
		new CLabel(_('Description'), 'description'),
		new CFormField((new CTextArea('description', $p['description']))
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setMaxlength(DB::getFieldLength('topology_prototype', 'description'))
			// an inherited prototype follows its template: only "Discover" is changed
			->setReadonly($data['inherited'] || $data['discovered'])
		)
	])
	->addItem([
		new CLabel(_('Discover'), 'discover'),
		new CFormField((new CCheckBox('discover', CTopologyRulePrototype::DISCOVER))
			->setChecked($p['discover'] == CTopologyRulePrototype::DISCOVER)
			->setEnabled(!$data['discovered'])
		)
	])
);

$buttons = [];

if (!$data['discovered']) {
	$buttons[] = [
		'title' => $new ? _('Add') : _('Update'),
		'class' => 'js-submit',
		'keepOpen' => true,
		'isSubmit' => true,
		'action' => 'topology_prototype_edit_popup.submit();'
	];
}

if (!$new && !$data['discovered'] && !$data['inherited']) {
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
