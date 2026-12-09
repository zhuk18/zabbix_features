<?php declare(strict_types = 0); ?>
<script>
// The popup "Rows" of the Snapshots view (UI spec 0.5 §12.7, D93; FR-C V-26, release 2): the rows of the snapshot of one topology rule, as JSON text. It is the overlay dialogue of the Zabbix frontend (overlayDialogue:
// the dialogue of the item Test, of the multiline input and of the widget select), not a window of its own. The data is from GET topology.snapshots.rows. Every string in it comes from the network or the server
// (a value of a row, a host name, a rule name): it is put in with textContent and never as HTML (FR-C V-8).
const topology_snapshot_rows = new class {
	text = {
		title: <?= json_encode(_('Rows of the snapshot')) ?>,
		copy: <?= json_encode(_('Copy')) ?>,
		copied: <?= json_encode(_('Copied')) ?>,
		close: <?= json_encode(_('Close')) ?>,
		host: <?= json_encode(_('Host')) ?>,
		rule: <?= json_encode(_('Rule')) ?>,
		type: <?= json_encode(_('Topology type')) ?>,
		clock: <?= json_encode(_('Snapshot time')) ?>,
		state: <?= json_encode(_('State')) ?>,
		received: <?= json_encode(_('Rows received')) ?>,
		total: <?= json_encode(_('Rows after the filter')) ?>,
		valid: <?= json_encode(_('Valid rows')) ?>,
		dropped: <?= json_encode(_('Rows dropped by the step')) ?>,
		showing: <?= json_encode(_('Showing %1$s of %2$s rows')) ?>,
		failed: <?= json_encode(_('The rows cannot be shown')) ?>
	};
	states = <?= json_encode([
		'fresh' => _('Fresh'), 'old' => _('Old'), 'not_used' => _('Not used'), 'none' => _('No data')
	]) ?>;

	init() {
		// on the document: the script is in the page before the table is (the body view is included after it)
		document.addEventListener('click', event => {
			const link = event.target.closest?.('.topology-snapshot-rows-link');

			if (link !== null && link !== undefined) {
				event.preventDefault();
				this.open(link.dataset.itemid, link);
			}
		});
	}

	// the number as the page prints it: a space between the thousands (1 000)
	number(value) {
		return String(value).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
	}

	line(label, value) {
		const row = document.createElement('div');
		const name = document.createElement('span');

		name.className = 'grey';
		name.textContent = label + ': ';
		row.append(name, document.createTextNode(value));

		return row;
	}

	async open(itemid, trigger) {
		const overlay = overlayDialogue({
			title: this.text.title,
			class: 'modal-popup topology-snapshot-rows-popup',
			buttons: [{title: this.text.close, class: 'btn-alt js-cancel', cancel: true, action: () => {}}]
		}, {trigger_element: trigger});

		try {
			const response = await fetch(`zabbix.php?action=topology.snapshots.rows&itemid=${encodeURIComponent(itemid)}`);
			const answer = await response.json();

			if (!response.ok || (answer.error !== undefined && answer.error !== null)) {
				throw new Error(answer.error?.messages?.join('\n') ?? this.text.failed);
			}

			this.show(overlay, answer);
		}
		catch (error) {
			overlay.setProperties({content: jQuery('<div>').addClass('msg-bad').text(`${this.text.failed}: ${error.message}`)});
			overlay.unsetLoading();
		}
	}

	show(overlay, answer) {
		const snapshot = answer.snapshot;
		const json = JSON.stringify(answer.rows, null, 2);          // an indent of 2, the keys in the stored order
		const head = document.createElement('div');

		head.className = 'topology-snapshot-rows-head';
		head.append(
			this.line(this.text.host, snapshot.host),
			this.line(this.text.rule, snapshot.rule),
			this.line(this.text.type, answer.topology_type_label),
			this.line(this.text.clock, answer.clock_text),
			this.line(this.text.state, this.states[snapshot.state] ?? snapshot.state),
			this.line(this.text.received, this.number(snapshot.rows_received)),
			this.line(this.text.total, this.number(snapshot.rows_total)),
			this.line(this.text.valid, this.number(snapshot.rows_valid)),
			this.line(this.text.dropped, this.number(snapshot.rows_dropped))
		);

		for (const reason of answer.reasons) {
			const row = document.createElement('div');

			row.className = 'grey topology-snapshot-reason';
			row.textContent = reason;
			head.append(row);
		}

		if (answer.rows_count > answer.rows_limit) {
			const row = document.createElement('div');

			row.className = 'topology-snapshot-rows-limit';
			row.textContent = this.text.showing.replace('%1$s', this.number(answer.rows_limit)).replace('%2$s', this.number(answer.rows_count));
			head.append(row);
		}

		const body = document.createElement('pre');

		body.className = 'topology-snapshot-rows-json';
		body.textContent = json;
		body.style.cssText = 'font-family:monospace;max-height:420px;max-width:900px;min-width:520px;overflow:auto;margin:8px 0 0;padding:8px;border:1px solid #d9d9d9;background:#f7f7f7;white-space:pre';
		body.tabIndex = 0;

		const content = document.createElement('div');

		content.append(head, body);
		overlay.setProperties({
			content: jQuery(content),
			buttons: [
				{
					title: this.text.copy,
					class: 'js-topology-snapshot-copy',
					keepOpen: true,
					action: overlay_of_button => {
						// the action gets the overlay; the button stays and says "Copied" (keepOpen: the dialogue is not closed)
						this.copy(json).then(() => {
							overlay.$dialogue.$footer.find('.js-topology-snapshot-copy').text(this.text.copied);
							overlay.unsetLoading();
						});

						return true;
					}
				},
				{title: this.text.close, class: 'btn-alt js-cancel', cancel: true, action: () => {}}
			]
		});
		overlay.unsetLoading();
	}

	async copy(text) {
		this.last_copied = text;                                        // what "Copy" passes to the clipboard, for the page check

		try {
			await navigator.clipboard.writeText(text);
		}
		catch (error) {
			// no clipboard permission (an insecure page, headless Chrome): the old way, with a text area that is selected
			const area = document.createElement('textarea');

			area.value = text;
			document.body.append(area);
			area.select();
			document.execCommand('copy');
			area.remove();
		}
	}
};
topology_snapshot_rows.init();
</script>
