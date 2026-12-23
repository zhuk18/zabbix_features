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

$this->includeJsFile('administration.topologyconfig.edit.js.php');

$form = (new CForm())
	->addItem((new CVar(CSRF_TOKEN_NAME, CCsrfTokenHelper::get('topologyconfig')))->removeId())
	->setId('topologyconfig-form')
	->setName('topologyconfig_form')
	->setAttribute('aria-labelledby', CHtmlPage::PAGE_TITLE_ID);

$form_grid = (new CFormGrid())
	->addItem([
		(new CLabel(_('Link is stale after'), 'topology_link_stale_period'))->setAsteriskMark(),
		new CFormField(
			(new CTextBox('topology_link_stale_period', $data['topology_link_stale_period'], false,
				CSettingsSchema::getFieldLength('topology_link_stale_period')
			))
				->setWidth(ZBX_TEXTAREA_TINY_WIDTH)
				->setAriaRequired()
		)
	])
	->addItem([
		(new CLabel(_('Maximum neighbors on a port'), 'topology_max_port_neighbors'))->setAsteriskMark(),
		new CFormField(
			(new CNumericBox('topology_max_port_neighbors', $data['topology_max_port_neighbors'], 6, false, false))
				->setWidth(ZBX_TEXTAREA_NUMERIC_STANDARD_WIDTH)
				->setAriaRequired()
		)
	])
	->addItem(
		new CFormActions(
			(new CSubmit('', _('Update')))->addClass('js-submit'),
			[(new CButton('', _('Reset defaults')))->addClass('js-reset-defaults')]
		)
	);

$form->addItem(
	(new CTabView())->addTab('topologyconfig-tab', _('Topology'), $form_grid)
);

(new CHtmlPage())
	->setTitle(_('Topology'))
	->setTitleSubmenu(getAdministrationGeneralSubmenu())
	->setDocUrl(CDocHelper::getUrl(CDocHelper::ADMINISTRATION_TOPOLOGY))
	->addItem($form)
	->show();

(new CScriptTag('
	view.init('.json_encode([
		'rules' => $data['js_validation_rules'],
		'default_values' => $data['default_values']
	]).');
'))
	->setOnDocumentReady()
	->show();
