'use strict';
// Task 242 part 10: the heading above the panel (#topology-details-title). A node panel (a manual Device too) has no heading (UI spec §12.5): the hidden element keeps no text of the panel before it.
// The two methods are taken out of the view's script (it is a PHP template and can't be loaded as a module).
const fs = require('fs');
const path = require('path');

const source = fs.readFileSync(path.join(__dirname, '../../ui/app/views/js/monitoring.topology.view.js.php'), 'utf8');
const method = name => {
	const found = source.match(new RegExp(`\\n\\t${name}\\(([^)]*)\\) \\{\\n([\\s\\S]*?)\\n\\t\\}\\n`));
	if (found === null) {
		throw new Error('no method ' + name);
	}
	return new Function('document', ...found[1].split(',').map(one => one.trim()).filter(Boolean), found[2]);
};

const title = {hidden: true, textContent: ''};
const document = {getElementById: id => id === 'topology-details-title' ? title : null};
let failed = 0;
const check = (ok, text) => {
	console.log((ok ? '  ok: ' : '  FAIL: ') + text);
	failed += ok ? 0 : 1;
};

method('setDetailsTitle')(document, 'Junction at SW1, port 3');
check(!title.hidden && title.textContent === 'Junction at SW1, port 3', 'a panel with a heading shows it');
method('hideDetailsTitle')(document);
check(title.hidden && title.textContent === '', 'the panel of a node: the heading is hidden and has no text of the panel before');
process.exit(failed ? 1 : 0);
