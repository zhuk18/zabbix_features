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

<script>
	const view = new class {
		init({context, parent_discoveryid, csrf_token}) {
			this.context = context;
			this.csrf_token = csrf_token;
			this.list_key = `topology_prototypes_${parent_discoveryid}`;

			document.getElementById('js-create').addEventListener('click', () => {
				ZABBIX.PopupManager.open('topologyprototype.edit', {parent_discoveryid, context});
			});

			document.addEventListener('click', e => {
				if (e.target.classList.contains('js-discover')) {
					this.#post(e.target, 'topologyprototype.updatediscover', [e.target.dataset.id],
						{discover: e.target.dataset.discover});
				}
				else if (e.target.classList.contains('js-massdiscover')) {
					this.#post(e.target, 'topologyprototype.updatediscover', Object.keys(chkbxRange.getSelectedIds()),
						{discover: e.target.dataset.discover});
				}
				else if (e.target.classList.contains('js-massdelete')) {
					const ids = Object.keys(chkbxRange.getSelectedIds());

					if (window.confirm(ids.length > 1
							? <?= json_encode(_('Delete selected topology prototypes?')) ?>
							: <?= json_encode(_('Delete selected topology prototype?')) ?>)) {
						this.#post(e.target, 'topologyprototype.delete', ids);
					}
				}
			});

			// save and delete from the modal window reload the list (the default of the popup manager)
			ZABBIX.EventHub.subscribe({
				require: {
					context: CPopupManager.EVENT_CONTEXT,
					event: CPopupManagerEvent.EVENT_SUBMIT
				},
				callback: () => uncheckTableRows(this.list_key)
			});
		}

		#post(target, action, topology_prototypeids, fields = {}) {
			const url = new URL('zabbix.php', location.href);

			url.searchParams.set('action', action);
			target.classList.add('is-loading');

			fetch(url.href, {
				method: 'POST',
				headers: {'Content-Type': 'application/json'},
				body: JSON.stringify({[CSRF_TOKEN_NAME]: this.csrf_token, context: this.context, topology_prototypeids,
					...fields
				})
			})
				.then(response => response.json())
				.then(response => {
					if ('error' in response) {
						postMessageError(response.error.title);
						postMessageDetails('error', response.error.messages);
					}
					else {
						postMessageOk(response.success.title);
						uncheckTableRows(this.list_key);
					}

					location.reload();
				})
				.catch(() => {
					clearMessages();
					addMessage(makeMessageBox('bad', [<?= json_encode(_('Unexpected server error.')) ?>]));
				})
				.finally(() => target.classList.remove('is-loading'));
		}
	}
</script>
