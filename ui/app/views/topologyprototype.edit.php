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

$form->addItem((new CFormGrid())
	->addItem([
		new CLabel(_('Discover topology')),
		new CFormField(
			(new CList([
				// always taken: a link starts at a port of the device
				(new CCheckBox('device'))
					->setLabel(_('Device and its ports'))
					->setChecked(true)
					->setEnabled(false),
				(new CCheckBox('links', CTopologyRulePrototype::LINKS_ON))
					->setLabel(_('Links to neighbors'))
					->setChecked($p['links'] == CTopologyRulePrototype::LINKS_ON)
					->setEnabled(!$data['discovered'])
			]))->addClass(ZBX_STYLE_LIST_CHECK_RADIO)
		)
	])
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
