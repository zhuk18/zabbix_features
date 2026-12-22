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

window.topology_prototype_edit_popup = new class {
	init() {
		this.overlay = overlays_stack.getById('topologyprototype.edit');
		this.dialogue = this.overlay.$dialogue[0];
		this.form_element = this.overlay.$dialogue.$body[0].querySelector('form');

		for (const box of this.form_element.querySelectorAll('.js-section-switch')) {
			box.addEventListener('change', () => this.#showSection(box.dataset.section, box.checked));
		}

		// D132: the field mapping is folded; "Change" opens the table of all fields, "Reset to defaults" empties it
		for (const link of this.form_element.querySelectorAll('.js-mapping-toggle')) {
			link.addEventListener('click', () => this.#toggleMapping(link.dataset.section));
		}

		for (const link of this.form_element.querySelectorAll('.js-mapping-reset')) {
			link.addEventListener('click', () => this.#resetMapping(link.dataset.section));
		}

		for (const input of this.form_element.querySelectorAll('.js-mapping-input')) {
			input.addEventListener('input', () => this.#refreshMapping(input.closest('[id^="topology-section-tab-"]')));
		}

		for (const box of this.form_element.querySelectorAll('.js-mapping-unused')) {
			box.addEventListener('change', () => {
				const input = box.closest('.form-field').querySelector('.js-mapping-input');

				input.disabled = box.checked;

				if (box.checked) {
					input.value = '';
				}

				this.#refreshMapping(box.closest('[id^="topology-section-tab-"]'));
			});
		}
	}

	/**
	 * A section that is turned off keeps its tab: the inputs of the tab are disabled (and so not sent) and the tab says that it is off (LLD spec 2.36 section 2.6).
	 */
	#showSection(section, on) {
		const tab = this.form_element.querySelector(`#topology-section-tab-${section}`);

		for (const element of tab.querySelectorAll('.js-section-off')) {
			element.classList.toggle(<?= json_encode(ZBX_STYLE_DISPLAY_NONE) ?>, on);
		}

		for (const input of tab.querySelectorAll('input, z-select')) {
			input.disabled = !on;
		}
	}

	#toggleMapping(section) {
		const tab = this.form_element.querySelector(`#topology-section-tab-${section}`);
		const rows = tab.querySelectorAll('.js-mapping-row');
		const hide = rows.length > 0 && !rows[0].classList.contains(<?= json_encode(ZBX_STYLE_DISPLAY_NONE) ?>);

		for (const row of rows) {
			row.classList.toggle(<?= json_encode(ZBX_STYLE_DISPLAY_NONE) ?>, hide);
		}
	}

	#resetMapping(section) {
		const tab = this.form_element.querySelector(`#topology-section-tab-${section}`);

		for (const box of tab.querySelectorAll('.js-mapping-unused')) {
			box.checked = false;
		}

		for (const input of tab.querySelectorAll('.js-mapping-input')) {
			input.value = '';
			input.disabled = false;
		}

		this.#refreshMapping(tab);
	}

	/**
	 * The mark of each changed field and the count of the summary line: a field is changed when its input has a text or "Not used" is ticked.
	 */
	#refreshMapping(tab) {
		let count = 0;

		for (const input of tab.querySelectorAll('.js-mapping-input')) {
			const box = input.closest('.form-field').querySelector('.js-mapping-unused');
			const changed = input.value !== '' || (box !== null && box.checked);

			input.closest('.form-field').querySelector('.js-mapping-mark').classList.toggle(<?= json_encode(ZBX_STYLE_DISPLAY_NONE) ?>, !changed);
			count += changed ? 1 : 0;
		}

		const summary = tab.querySelector('.js-mapping-summary');

		summary.textContent = count === 0
			? summary.dataset.default
			: (count === 1 ? summary.dataset.one : summary.dataset.many).replace('%1$s', count);
	}

	/**
	 * The tab to open after a failed save, by the path of the message ("/1/sections/2/name_template": the second section that the window sent); null: no tab of its own.
	 */
	#failedTab(messages, fields) {
		const tabs = [<?= json_encode(ZBX_TOPOLOGY_SECTION_DEVICE) ?>, <?= json_encode(ZBX_TOPOLOGY_SECTION_PORT) ?>, <?= json_encode(ZBX_TOPOLOGY_SECTION_NEIGHBOR) ?>];
		const sent = Object.keys(fields.sections ?? {}).map(Number).sort((a, b) => a - b);

		for (const message of messages) {
			const match = /\/sections\/(\d+)/.exec(message);

			if (match !== null) {
				return sent[Number(match[1]) - 1] !== undefined ? 1 + tabs.indexOf(sent[Number(match[1]) - 1]) : 0;
			}

			if (message.includes('sections')) {
				return 0;
			}
		}

		return null;
	}

	submit() {
		this.#post('topologyprototype.save', getFormFields(this.form_element));
	}

	delete() {
		const fields = getFormFields(this.form_element);

		this.#post('topologyprototype.delete', {
			[CSRF_TOKEN_NAME]: fields[CSRF_TOKEN_NAME],
			context: fields.context,
			topology_prototypeids: [fields.topology_prototypeid]
		});
	}

	#post(action, data) {
		this.sent = data;

		const url = new URL('zabbix.php', location.href);

		url.searchParams.set('action', action);
		this.overlay.setLoading();

		for (const message of this.form_element.parentNode.querySelectorAll('.msg-good, .msg-bad, .msg-warning')) {
			message.remove();
		}

		fetch(url.href, {
			method: 'POST',
			headers: {'Content-Type': 'application/json'},
			body: JSON.stringify(data)
		})
			.then(response => response.json())
			.then(response => {
				if ('error' in response) {
					throw {error: response.error};
				}

				overlayDialogueDestroy(this.overlay.dialogueid);
				this.dialogue.dispatchEvent(new CustomEvent('dialogue.submit', {detail: response}));
			})
			.catch(exception => {
				const [title, messages] = typeof exception === 'object' && 'error' in exception
					? [exception.error.title, exception.error.messages]
					: [null, [<?= json_encode(_('Unexpected server error.')) ?>]];
				const message_box = makeMessageBox('bad', messages, title)[0];

				this.form_element.parentNode.insertBefore(message_box, this.form_element);

				const tab = typeof exception === 'object' && 'error' in exception
					? this.#failedTab(exception.error.messages ?? [], this.sent) : null;

				if (tab !== null) {
					jQuery('#topology-prototype-tabs').tabs({active: tab});
				}
			})
			.finally(() => this.overlay.unsetLoading());
	}
};
