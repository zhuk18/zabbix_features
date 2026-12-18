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
// nothing of a prototype of a discovered rule is changed; of an inherited one only "discover"
$locked = $data['inherited'] || $data['discovered'];
$new = $p['topology_prototypeid'] == 0;
// the blocks in their order (LLD spec 2.34 §2.6)
$titles = [
	ZBX_TOPOLOGY_SECTION_DEVICE => _('This device'),
	ZBX_TOPOLOGY_SECTION_PORT => _('Ports'),
	ZBX_TOPOLOGY_SECTION_NEIGHBOR => _('Neighbors')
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

foreach ($titles as $section => $title) {
	// LLD spec 2.35 section 2.6: a new prototype opens with all three sections on
	$on = $new || array_key_exists($section, $data['sections']);
	$stored = array_key_exists($section, $data['sections']) ? $data['sections'][$section]
		: ['source' => CTopologyRulePrototype::SOURCE_MACRO, 'source_macro' => '', 'name_template' => '', 'key_template' => '', 'fields' => []];
	$values = array_column($stored['fields'], 'value', 'name');
	$prefix = 'sections['.$section.']';
	$editable = !$locked && $on;

	$grid->addItem([
		(new CLabel($title, 'section_'.$section))->addClass(ZBX_STYLE_WORDBREAK),
		new CFormField((new CCheckBox($prefix.'[on]'))
			->setId('section_'.$section)
			->addClass('js-section-switch')
			->setAttribute('data-section', $section)
			->setChecked($on)
			->setEnabled(!$locked)
		)
	]);

	// a row of a block is shown, and its input sent, only while the box of the block is ticked
	$row = static function (CTag $label, CTag $input) use ($section, $on): array {
		$field = new CFormField($input);

		foreach ([$label, $field] as $element) {
			$element->setAttribute('data-section', $section);
			$element->addClass('js-section');

			if (!$on) {
				$element->addClass(ZBX_STYLE_DISPLAY_NONE);
			}
		}

		return [$label, $field];
	};

	// the macros that the row contract requires of the section are marked and come first in the block (D119); the save checks none of them: an empty field takes the macro of the same name, the
	// rows are checked when they arrive
	$required = [];
	$other = [];
	$contract = CTopologySection::getContract($section);

	if ($section == ZBX_TOPOLOGY_SECTION_NEIGHBOR) {
		$other[] = $row(new CLabel(_('Source'), 'label-source'),
			(new CSelect($prefix.'[source]'))
				->setId('source')
				->setFocusableElementId('label-source')
				->setValue($stored['source'])
				->setDisabled(!$editable)
				->addOptions(CSelect::createOptionsFromArray([
					CTopologyRulePrototype::SOURCE_LLDP => 'LLDP',
					CTopologyRulePrototype::SOURCE_CDP => 'CDP',
					CTopologyRulePrototype::SOURCE_MACRO => _('From a macro')
				]))
		);
		$other[] = $row(new CLabel(_('Source macro'), 'source_macro'),
			(new CTextBox($prefix.'[source_macro]', $stored['source_macro']))
				->setId('source_macro')
				->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
				->setAttribute('placeholder', '{#SOURCE}')
				->setEnabled($editable)
		);
	}

	foreach ($data['contract_fields'][$section] as $macro) {
		$id = 'field_'.$section.'_'.md5($macro);
		$label = new CLabel($macro, $id);
		$input = (new CTextBox($prefix.'[field]['.$macro.']', $values[$macro] ?? ''))
			->setId($id)
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setAttribute('placeholder', $macro)
			->setAttribute('maxlength', 2048)
			->setEnabled($editable);
		$hint = null;
		$is_required = false;

		if (in_array($macro, $contract['required'], true)) {
			$label->setAsteriskMark();
			$input->setAriaRequired();
			$is_required = true;

			if ($macro === '{#IFINDEX}' && $contract['snmpindex_fallback']) {
				$hint = [$id, _s('(%1$s is accepted when %2$s is absent)', CTopologySection::SNMPINDEX_MACRO, $macro)];
			}
		}

		foreach ($contract['one_of'] as $number => $group) {
			if (in_array($macro, $group, true)) {
				$group_id = 'group_'.$section.'_'.$number;
				$label->setAsteriskMark();
				$input->setAriaRequired()->setAttribute('aria-describedby', $group_id);
				$is_required = true;

				if ($macro === end($group)) {
					$hint = [$group_id, _s('At least one of these: %1$s', implode(', ', $group))];
				}
			}
		}

		$rows = [$row($label, $input)];

		if ($hint !== null) {
			$rows[] = $row((new CLabel(''))->addClass('js-hint'),
				(new CDiv($hint[1]))
					->setId($hint[0])
					->addClass(ZBX_STYLE_GREY)
					->addStyle('max-width: '.ZBX_TEXTAREA_STANDARD_WIDTH.'px; white-space: normal;')
			);
		}

		if ($is_required) {
			$required = array_merge($required, $rows);
		}
		else {
			$other = array_merge($other, $rows);
		}
	}

	$other[] = $row(
		new CLabel([_('Observation name'),
			makeHelpIcon(_('Name of each observation row, shown in the list of topology observations of the host. Supports LLD macros. If empty, the default name of the type is used.'))
		], 'name_template_'.$section),
		(new CTextBox($prefix.'[name_template]', $stored['name_template']))
			->setId('name_template_'.$section)
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setAttribute('placeholder', _('Default of the section'))
			->setAttribute('maxlength', 255)
			->setEnabled($editable)
	);
	$other[] = $row(
		new CLabel([_('Observation key'),
			makeHelpIcon([
				new CDiv(_('Tells Zabbix which observation from the previous value this row is. Rows with the same key are the same port or neighbor; a key that stops coming marks its row as lost. Use values that do not change between polls. Supports LLD macros. If empty, the default key is used:')),
				// the defaults of every section, in every block (lld_topology.c lld_topology_key_default())
				new CDiv(_s('Port: %1$s', '{#IFINDEX}')),
				new CDiv(_s('Neighbor, LLDP: %1$s', '{#LOC_PORT_NUM}/{#REM_CHASSIS_TYPE}/{#REM_CHASSIS}/{#REM_PORT}')),
				new CDiv(_s('Neighbor, CDP: %1$s', '{#IFINDEX}/{#REM_SYSNAME}/{#REM_PORT}')),
				new CDiv(_s('Device: %1$s', 'device')),
				new CDiv(_('If the remote chassis (LLDP) or name (CDP) is missing, the default uses the management address, then the other identity.'))
			])
		], 'key_template_'.$section),
		(new CTextBox($prefix.'[key_template]', $stored['key_template']))
			->setId('key_template_'.$section)
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setAttribute('placeholder', _('Default of the section'))
			->setAttribute('maxlength', 255)
			->setEnabled($editable)
	);

	foreach (array_merge($required, $other) as $item) {
		$grid->addItem($item);
	}
}

$grid->addItem([
	new CLabel(_('Discover'), 'discover'),
	new CFormField((new CCheckBox('discover', CTopologyRulePrototype::DISCOVER))
		->setUncheckedValue(CTopologyRulePrototype::NO_DISCOVER)
		->setChecked($p['discover'] == CTopologyRulePrototype::DISCOVER)
		->setEnabled(!$data['discovered'])
	)
]);

$form->addItem($grid);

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
