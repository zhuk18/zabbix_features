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
	}

	/**
	 * The rows of a block: the source (Neighbors), the contract macros of the section as the default mapping, the name and key templates.
	 */
	#showSection(section, shown) {
		for (const element of this.form_element.querySelectorAll(`.js-section[data-section="${section}"]`)) {
			element.classList.toggle(<?= json_encode(ZBX_STYLE_DISPLAY_NONE) ?>, !shown);

			for (const input of element.querySelectorAll('input, z-select')) {
				input.disabled = !shown;
			}
		}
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
			})
			.finally(() => this.overlay.unsetLoading());
	}
};
