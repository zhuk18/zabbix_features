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
// the sections in the order of their tabs (LLD spec 2.36 §2.6): Device, Ports, Neighbors
$titles = [
	ZBX_TOPOLOGY_SECTION_DEVICE => _('Device'),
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

// the first tab: the rule, a box for each section, Discover (D124); each section has a tab of its own
$grid = (new CFormGrid())->addItem([new CLabel(_('Discovery rule')), new CFormField($data['discovery_rule']['name'])]);
$grids = [];

foreach ($titles as $section => $title) {
	// LLD spec 2.35 section 2.6: a new prototype opens with all three sections on
	$on = $new || array_key_exists($section, $data['sections']);
	$stored = array_key_exists($section, $data['sections']) ? $data['sections'][$section]
		: ['source' => CTopologyRulePrototype::SOURCE_MACRO, 'source_macro' => '', 'name_template' => '', 'key_template' => '', 'fields' => []];
	$values = array_column($stored['fields'], 'value', 'name');
	$prefix = 'sections['.$section.']';
	$editable = !$locked && $on;
	$grids[$section] = new CFormGrid();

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

	// the tab of a section that is off stays: its inputs are not sent and not editable, and it says so
	$off_label = (new CLabel(''))->addClass('js-section-off');
	$off_field = (new CFormField(_('This section is off.')))->addClass(ZBX_STYLE_GREY)->addClass('js-section-off');

	if ($on) {
		$off_label->addClass(ZBX_STYLE_DISPLAY_NONE);
		$off_field->addClass(ZBX_STYLE_DISPLAY_NONE);
	}

	$grids[$section]->addItem([$off_label, $off_field]);

	$row = static fn (CTag $label, $input): array => [$label, new CFormField($input)];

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
					CTopologyRulePrototype::SOURCE_MNDP => 'MNDP',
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

	// D132: the mapping is shown only where it differs from the default macros of the section; the table of all fields opens with "Change", or at once when the section has a difference
	$changed = count($values);
	$mapping_open = $changed > 0;
	$mapping_class = 'js-mapping-row-'.$section;
	$mapped = [];

	foreach ($data['contract_fields'][$section] as $macro) {
		$id = 'field_'.$section.'_'.md5($macro);
		$is_unused = array_key_exists($macro, $values) && $values[$macro] === '';
		$label = new CLabel($macro, $id);
		$input = (new CTextBox($prefix.'[field]['.$macro.']', $is_unused ? '' : ($values[$macro] ?? '')))
			->setId($id)
			->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
			->setAttribute('placeholder', $macro)
			->setAttribute('maxlength', 2048)
			->addClass('js-mapping-input')
			->setAttribute('data-macro', $macro)
			->setEnabled($editable && !$is_unused);
		// a field that the row identity needs cannot be "not used" (D132)
		$never_empty = in_array($macro, CTopologySection::getFieldsNeverEmpty($section), true);
		$unused_box = $never_empty ? null : (new CCheckBox($prefix.'[unused]['.$macro.']'))
			->setId($id.'_unused')
			->addClass('js-mapping-unused')
			->setLabel(_('Not used'))
			->setChecked($is_unused)
			->setEnabled($editable);
		$mark = (new CSpan('●'))->addClass('js-mapping-mark')->setTitle(_('Changed'));

		if (!isset($values[$macro])) {
			$mark->addClass(ZBX_STYLE_DISPLAY_NONE);
		}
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

		$rows = [$row($label, $unused_box === null ? [$input, $mark] : [$input, $unused_box, $mark])];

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
			$mapped = array_merge($mapped, $rows);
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

	// the fields: the required ones first (D119)
	$mapping_rows = array_merge($required, $mapped);

	foreach ($other as $item) {
		$grids[$section]->addItem($item);
	}

	$summary = (new CSpan($changed > 0 ? _n('Field mapping: %1$s field changed', 'Field mapping: %1$s fields changed', $changed) : _('Field mapping: default macros of the section')))
		->addClass('js-mapping-summary')
		->setAttribute('data-default', _('Field mapping: default macros of the section'))
		->setAttribute('data-one', _('Field mapping: %1$s field changed'))
		->setAttribute('data-many', _('Field mapping: %1$s fields changed'));
	$grids[$section]->addItem([
		(new CLabel(''))->addClass('js-mapping-head'),
		new CFormField([$summary, ' ',
			(new CLink($locked ? _('Show') : _('Change')))
				->addClass('js-mapping-toggle')
				->setAttribute('data-section', $section)
				->setAttribute('role', 'button')
				->setAttribute('href', 'javascript:void(0)')
		])
	]);

	foreach ($mapping_rows as $item) {
		foreach ($item as $part) {
			$part->addClass('js-mapping-row');

			if (!$mapping_open) {
				$part->addClass(ZBX_STYLE_DISPLAY_NONE);
			}
		}

		$grids[$section]->addItem($item);
	}

	$reset = (new CLink(_('Reset to defaults')))
		->addClass('js-mapping-reset')
		->setAttribute('data-section', $section)
		->setAttribute('href', 'javascript:void(0)');

	if ($locked) {
		$reset->addClass(ZBX_STYLE_DISPLAY_NONE);
	}

	$reset_row = [(new CLabel(''))->addClass('js-mapping-row'), (new CFormField($reset))->addClass('js-mapping-row')];

	if (!$mapping_open) {
		foreach ($reset_row as $part) {
			$part->addClass(ZBX_STYLE_DISPLAY_NONE);
		}
	}

	$grids[$section]->addItem($reset_row);
}

$grid->addItem([
	new CLabel(_('Discover'), 'discover'),
	new CFormField((new CCheckBox('discover', CTopologyRulePrototype::DISCOVER))
		->setUncheckedValue(CTopologyRulePrototype::NO_DISCOVER)
		->setChecked($p['discover'] == CTopologyRulePrototype::DISCOVER)
		->setEnabled(!$data['discovered'])
	)
]);

// D127: as the description of an item prototype; read-only on an inherited prototype (it follows its template)
$grid->addItem([
	new CLabel(_('Description'), 'description'),
	new CFormField((new CTextArea('description', $p['description']))
		->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
		->setMaxlength(DB::getFieldLength('topology_prototype', 'description'))
		->setReadonly($locked)
	)
]);

$tabs = (new CTabView(['id' => 'topology-prototype-tabs']))
	->setSelected(0)
	->addTab('topology-prototype-tab', _('Topology prototype'), $grid);

foreach ($titles as $section => $title) {
	$tabs->addTab('topology-section-tab-'.$section, $title, $grids[$section]);
}

$form->addItem($tabs);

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
