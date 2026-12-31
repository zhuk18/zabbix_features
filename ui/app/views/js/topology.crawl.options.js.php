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
 */
?>

window.topology_discover_popup = new class {

	init() {
		this.overlay = overlays_stack.getById('topology.crawl.options');
		this.form = this.overlay.$dialogue.$body[0].querySelector('form');

		this.form.addEventListener('change', () => this.#update());
		this.overlay.$dialogue.$footer[0].querySelector('.js-submit').addEventListener('click', () => this.#submit());
		this.form.addEventListener('submit', event => event.preventDefault());

		this.#update();
	}

	#value(name) {
		return this.form.querySelector(`[name="${name}"]`)?.value ?? '';
	}

	#update() {
		const by_proxy = this.form.querySelector('[name="discovery_by"]:checked').value
			== <?= ZBX_DISCOVERY_BY_PROXY ?>;
		const v3 = this.#value('snmp_version') == <?= SNMP_V3 ?>;
		const level = this.#value('snmp_securitylevel');

		for (const element of this.form.querySelectorAll('.js-field-proxy')) {
			element.style.display = by_proxy ? '' : 'none';
		}

		for (const element of this.form.querySelectorAll('.js-snmp-v12')) {
			element.style.display = v3 ? 'none' : '';
		}

		for (const element of this.form.querySelectorAll('.js-snmp-v3')) {
			const hidden = !v3
				|| (element.classList.contains('js-snmp-auth')
					&& level == <?= ITEM_SNMPV3_SECURITYLEVEL_NOAUTHNOPRIV ?>)
				|| (element.classList.contains('js-snmp-priv') && level != <?= ITEM_SNMPV3_SECURITYLEVEL_AUTHPRIV ?>);

			element.style.display = hidden ? 'none' : '';
		}
	}

	#submit() {
		const fields = getFormFields(this.form);
		const url = new Curl('zabbix.php');

		url.setArgument('action', 'topology.crawl.discover');
		url.setArgument(CSRF_TOKEN_NAME, <?= json_encode(CCsrfTokenHelper::get('topology')) ?>);

		for (const element of this.form.parentNode.querySelectorAll('.msg-good, .msg-bad, .msg-warning')) {
			element.remove();
		}

		delete fields[CSRF_TOKEN_NAME];
		fields.proxyid = fields.proxyid ?? '0';

		fetch(url.getUrl(), {
			method: 'POST',
			headers: {'Content-Type': 'application/json'},
			body: JSON.stringify(fields)
		})
			.then(response => response.json())
			.then(response => {
				if ('error' in response) {
					throw response.error;
				}

				overlayDialogueDestroy(this.overlay.dialogueid);
				this.#showSuccess(response.success);
			})
			.catch(error => {
				const messages = error.messages ?? [<?= json_encode(_('Unexpected server error.')) ?>];

				this.form.parentNode.insertBefore(makeMessageBox('bad', messages, error.title)[0], this.form);
				this.overlay.unsetLoading();
			});
	}

	// The message of "Discover", with links to the rule and the action, on the page that the dialog was opened on.
	#showSuccess(success) {
		const message_box = makeMessageBox('good', [], success.title)[0];
		const link = (label, href) => Object.assign(document.createElement('a'), {href, textContent: label});

		message_box.querySelector('span').append(' ', link(<?= json_encode(_('Rule')) ?>, success.rule_url),
			'\u00a0\u00a0', link(<?= json_encode(_('Action')) ?>, success.action_url));
		clearMessages();
		addMessage(message_box);
	}
};
