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
 * The dialog "Discover network" (UI spec §12.12, D250, D251).
 *
 * @var CView $this
 * @var array $data
 */

$values = $data['values'];

$form = (new CForm('post'))
	->setId('topology-discover-form')
	->setName('topology_discover_form')
	->setAttribute('autocomplete', 'off')
	->addItem((new CSubmitButton())->addClass(ZBX_STYLE_FORM_SUBMIT_HIDDEN));

// a value of the host that holds a macro of the host: the field stays empty and says why
$hint = static fn (string $field) => in_array($field, $values['macro_fields'], true)
	? (new CDiv(_('The macro of the host does not work in a discovery rule: enter the value.')))->addClass(ZBX_STYLE_GREY)
	: null;

$text = static fn (string $name, int $maxlength) => (new CTextBox($name, $values[$name], false, $maxlength))
	->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH);

$select = static fn (string $name, array $options, string $value) => (new CSelect($name))
	->setId($name)
	->setFocusableElementId('label-'.$name)
	->addOptions(CSelect::createOptionsFromArray($options))
	->setValue($value)
	->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH);

$v3 = static fn (CLabel|CFormField $element) => $element->addClass('js-snmp-v3');
$v12 = static fn (CLabel|CFormField $element) => $element->addClass('js-snmp-v12');

$form_grid = (new CFormGrid())
	->addItem([
		new CLabel(_('Discovery by'), 'discovery_by'),
		new CFormField(
			(new CRadioButtonList('discovery_by', (int) $values['discovery_by']))
				->addValue(_('Server'), ZBX_DISCOVERY_BY_SERVER)
				->addValue(_('Proxy'), ZBX_DISCOVERY_BY_PROXY)
				->setModern()
		)
	])
	->addItem(
		(new CFormField(
			(new CMultiSelect([
				'name' => 'proxyid',
				'object_name' => 'proxies',
				'multiple' => false,
				'data' => $data['ms_proxy'],
				'popup' => [
					'parameters' => [
						'srctbl' => 'proxies',
						'srcfld1' => 'proxyid',
						'srcfld2' => 'name',
						'dstfrm' => $form->getName(),
						'dstfld1' => 'proxyid'
					]
				]
			]))->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
		))->addClass('js-field-proxy')
	)
	->addItem([
		(new CLabel(_('IP range'), 'iprange'))->setAsteriskMark(),
		new CFormField([
			(new CTextBox('iprange', $values['iprange'], false, DB::getFieldLength('drules', 'iprange')))
				->setWidth(ZBX_TEXTAREA_STANDARD_WIDTH)
				->setAriaRequired()
				->setAttribute('autofocus', 'autofocus'),
			(new CDiv(_('Hosts that exist at these addresses get the host group and the template too.')))->addClass(ZBX_STYLE_GREY)
		])
	])
	->addItem([
		new CLabel(_('SNMP version'), 'label-snmp_version'),
		new CFormField($select('snmp_version', [SNMP_V1 => 'SNMPv1', SNMP_V2C => 'SNMPv2', SNMP_V3 => 'SNMPv3'], $values['snmp_version']))
	])
	->addItem([
		$v12((new CLabel(_('SNMP community'), 'snmp_community'))),
		$v12(new CFormField([$text('snmp_community', 64), $hint('snmp_community')]))
	])
	->addItem([
		$v3(new CLabel(_('Context name'), 'snmp_contextname')),
		$v3(new CFormField([$text('snmp_contextname', 255), $hint('snmp_contextname')]))
	])
	->addItem([
		$v3(new CLabel(_('Security name'), 'snmp_securityname')),
		$v3(new CFormField([$text('snmp_securityname', 64), $hint('snmp_securityname')]))
	])
	->addItem([
		$v3(new CLabel(_('Security level'), 'label-snmp_securitylevel')),
		$v3(new CFormField($select('snmp_securitylevel', [
			ITEM_SNMPV3_SECURITYLEVEL_NOAUTHNOPRIV => 'noAuthNoPriv',
			ITEM_SNMPV3_SECURITYLEVEL_AUTHNOPRIV => 'authNoPriv',
			ITEM_SNMPV3_SECURITYLEVEL_AUTHPRIV => 'authPriv'
		], (string) $values['snmp_securitylevel'])))
	])
	->addItem([
		$v3((new CLabel(_('Authentication protocol'), 'label-snmp_authprotocol'))->addClass('js-snmp-auth')),
		$v3((new CFormField($select('snmp_authprotocol', getSnmpV3AuthProtocols(), (string) $values['snmp_authprotocol'])))->addClass('js-snmp-auth'))
	])
	->addItem([
		$v3((new CLabel(_('Authentication passphrase'), 'snmp_authpassphrase'))->addClass('js-snmp-auth')),
		$v3((new CFormField([$text('snmp_authpassphrase', 64), $hint('snmp_authpassphrase')]))->addClass('js-snmp-auth'))
	])
	->addItem([
		$v3((new CLabel(_('Privacy protocol'), 'label-snmp_privprotocol'))->addClass('js-snmp-priv')),
		$v3((new CFormField($select('snmp_privprotocol', getSnmpV3PrivProtocols(), (string) $values['snmp_privprotocol'])))->addClass('js-snmp-priv'))
	])
	->addItem([
		$v3((new CLabel(_('Privacy passphrase'), 'snmp_privpassphrase'))->addClass('js-snmp-priv')),
		$v3((new CFormField([$text('snmp_privpassphrase', 64), $hint('snmp_privpassphrase')]))->addClass('js-snmp-priv'))
	])
	->addItem([
		(new CLabel(_('Host group'), 'label-groupid'))->setAsteriskMark(),
		new CFormField($select('groupid', ['' => ''] + $data['groups'], (string) $values['groupid']))
	])
	->addItem([
		new CLabel(_('Template'), 'label-templateid'),
		new CFormField($select('templateid', ['' => _('None')] + $data['templates'], (string) $values['templateid']))
	]);

$form->addItem($form_grid);

$output = [
	'header' => _('Discover network'),
	'body' => $form->toString(),
	'buttons' => [
		[
			'title' => _('Discover'),
			'class' => 'js-submit',
			'keepOpen' => true,
			'isSubmit' => true
		]
	],
	'script_inline' => getPagePostJs().
		$this->readJsFile('topology.crawl.options.js.php').
		'topology_discover_popup.init();'
];

if ($data['user']['debug_mode'] == GROUP_DEBUG_MODE_ENABLED) {
	CProfiler::getInstance()->stop();
	$output['debug'] = CProfiler::getInstance()->make()->toString();
}

echo json_encode($output);
