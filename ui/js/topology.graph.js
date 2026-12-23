/*
 * The pure parts of the topology graph (topology-1-model.md §12.1 "Node placement", §12.2 "Size", "Label placement", §12.3 "Parallel links"): no DOM, no d3, so that node can test them
 * (database/topology/test_topology_graph.js). The page (monitoring.topology.view.js.php) calls these functions and draws what they return.
 */
(function (root, factory) {
	if (typeof module === 'object' && module.exports) {
		module.exports = factory();
	}
	else {
		root.TopologyGraph = factory();
	}
})(typeof self !== 'undefined' ? self : this, function () {
	'use strict';

	const MAX_LABEL_PX = 160;
	const LABEL_GAP = 3;
	const JUNCTION_SIZE = 14;
	const SIZES = {
		large: {w: 44, h: 44, font: 12},
		small: {w: 30, h: 30, font: 10}
	};
	// the box of a node (shape and label) never gets closer than this to another box
	const BOX_GAP = 8;
	// the arc of an unfolded group (§12.8, 2.74): the largest radius of the first row, and the distance of the second row
	const RADIUS_MAX = 200;
	const ROW_STEP = 50;

	/** A rough width of a text in px when the page has no canvas (node tests): 0.6 of the font size per character. */
	const approxMeasure = (text, font) => String(text).length * font * 0.6;

	/**
	 * "1 reporter has new data since the last run" / "<N> reporters have new data since the last run" with the time of the last run; only the time when N is 0 (FR-C V-21, model §12.7).
	 * t = {one, many, last}: the three texts with %1$s; time = the already formatted time of the last run or ''.
	 */
	function runInfoText(n, time, t) {
		const parts = [];
		n = Number(n ?? 0);
		if (n > 0) {
			parts.push((n === 1 ? t.one : t.many).replace('%1$s', String(n)));
		}
		if (time) {
			parts.push(t.last.replace('%1$s', time));
		}
		return parts.join(' · ');
	}

	/**
	 * The run state of the page header (task 188, sheet 11): the dot and the button. kind: 'progress' (a spinner), 'requested', 'new-data', 'finished' (a run ended while the page was open),
	 * 'idle' (a grey dot) or '' (no dot). "Run reconciliation" is disabled while a run is requested or in progress (FR-C V-21); `busy` says it when the request is not a user's (a timer or data request has no dot).
	 */
	function applyRunState(kind, busy = null) {
		const line = document.getElementById('topology-run-line');
		if (line) {
			line.dataset.state = kind || '';
		}
		const button = document.getElementById('topology-ingest-run');
		if (button) {
			button.disabled = busy ?? (kind === 'progress' || kind === 'requested');
		}
	}

	/** The same line in parts, for the page (2.72: the time is the link to the last run view): {note: "N reporters have…" or '', before: "Last run: ", time, after: ''}. */
	function runInfoParts(n, time, t) {
		n = Number(n ?? 0);
		const [before, after] = t.last.split('%1$s');
		return {note: n > 0 ? (n === 1 ? t.one : t.many).replace('%1$s', String(n)) : '', before: time ? before : '', time: time || '', after: time ? (after ?? '') : ''};
	}

	/** A label longer than max_px is cut in the middle: the start and the end stay ("SW19-09…6000-24G"). */
	function cutMiddle(text, max_px, font, measure = approxMeasure) {
		text = String(text);
		if (measure(text, font) <= max_px) {
			return text;
		}
		const chars = Array.from(text);
		for (let keep = chars.length - 1; keep >= 2; keep--) {
			const head = Math.ceil(keep / 2);
			const tail = keep - head;
			const cut = chars.slice(0, head).join('') + '…' + chars.slice(chars.length - tail).join('');
			if (measure(cut, font) <= max_px) {
				return cut;
			}
		}
		return '…';
	}

	/** Large = Host, Proxy, or a Device without association with two or more links; small = a leaf, a Device without a link, a leaf group node (§12.2 "Size"). */
	function sizeOf(node, link_count) {
		if (node.type === 'group' || node.type === 'junction') {
			return 'small';
		}
		if (node.type === 'host' || node.type === 'proxy') {
			return 'large';
		}
		return link_count >= 2 ? 'large' : 'small';
	}

	/**
	 * The geometry of a node: the shape and the box that includes the label (the collision box). x, y is the centre of the shape; the label is under it.
	 * Sets node.size, node.shape_w, node.shape_h, node.font, node.label_text, node.box = {w, h, top, bottom} (top/bottom relative to y).
	 */
	function layoutNode(node, size, measure = approxMeasure) {
		// a Junction projection (§12.6): a small circle on the anchor Port; its label is the name of the Port
		const s = node.type === 'junction' ? {...SIZES.small, w: JUNCTION_SIZE, h: JUNCTION_SIZE} : SIZES[size];
		const label = node.label ?? node.name ?? '?';
		node.size = size;
		node.shape_w = s.w;
		node.shape_h = s.h;
		node.font = s.font;
		node.label_text = cutMiddle(label, MAX_LABEL_PX, s.font, measure);
		const label_w = Math.min(MAX_LABEL_PX, measure(node.label_text, s.font));
		// the severity name under the name (UI spec 0.7 §12.10 item 5.2: the graph reads in greyscale): a second line of a Host that has problems (not a disabled one)
		node.severity_line = node.type === 'host' && !node.disabled && node.severity !== null && node.severity !== undefined && (node.severity_name ?? '') !== '';
		const label_h = Math.ceil(s.font * 1.25) * (node.severity_line ? 2 : 1);
		node.box = {
			w: Math.max(s.w, label_w) + 2,
			h: s.h + LABEL_GAP + label_h,
			top: -s.h / 2,
			bottom: s.h / 2 + LABEL_GAP + label_h
		};
		return node;
	}

	const rect = node => ({
		left: node.x - node.box.w / 2, right: node.x + node.box.w / 2,
		top: node.y + node.box.top, bottom: node.y + node.box.bottom
	});

	const overlaps = (a, b, gap = 0) => {
		const ra = rect(a);
		const rb = rect(b);
		return ra.left < rb.right + gap && rb.left < ra.right + gap && ra.top < rb.bottom + gap && rb.top < ra.bottom + gap;
	};

	/** The pairs of nodes whose boxes (shape and label) overlap. */
	function overlappingPairs(nodes, gap = 0) {
		const out = [];
		for (let i = 0; i < nodes.length; i++) {
			for (let j = i + 1; j < nodes.length; j++) {
				if (overlaps(nodes[i], nodes[j], gap)) {
					out.push([nodes[i], nodes[j]]);
				}
			}
		}
		return out;
	}

	/**
	 * Moves nodes apart until no two boxes overlap (with BOX_GAP between them), inside the bounds {width, height, padding}. A node with fx/fy (dragged) does not move. The nodes are placed one
	 * after the other (the fixed ones first); a node whose box meets a placed box goes to the nearest free place around where it was (rings of growing radius). Returns true when every node
	 * has its place without overlap; when the bounds are too small for the boxes it returns false (the caller makes the bounds larger).
	 */
	function resolveOverlaps(nodes, bounds) {
		const pad = bounds.padding ?? 0;
		const inside = node => node.x - node.box.w / 2 >= pad && node.x + node.box.w / 2 <= bounds.width - pad
			&& node.y + node.box.top >= pad && node.y + node.box.bottom <= bounds.height - pad;
		const clamp = node => {
			node.x = Math.max(pad + node.box.w / 2, Math.min(bounds.width - pad - node.box.w / 2, node.x));
			node.y = Math.max(pad - node.box.top, Math.min(bounds.height - pad - node.box.bottom, node.y));
		};
		const fixed = node => node.fx !== undefined && node.fx !== null;
		const order = [...nodes.filter(fixed), ...nodes.filter(node => !fixed(node))];
		const placed = [];
		const free = node => !placed.some(other => overlaps(node, other, BOX_GAP));
		const step = 14;
		const reach = Math.hypot(bounds.width, bounds.height);
		let all_placed = true;
		order.forEach(node => {
			if (!fixed(node)) {
				clamp(node);
				if (!free(node)) {
					const x0 = node.x;
					const y0 = node.y;
					let found = false;
					for (let radius = step; radius <= reach && !found; radius += step) {
						const count = Math.max(8, Math.ceil(2 * Math.PI * radius / step));
						for (let k = 0; k < count && !found; k++) {
							const angle = (k / count) * 2 * Math.PI;
							node.x = x0 + radius * Math.cos(angle);
							node.y = y0 + radius * Math.sin(angle);
							if (inside(node) && free(node)) {
								found = true;
							}
						}
					}
					if (!found) {
						node.x = x0;
						node.y = y0;
						all_placed = false;
					}
				}
			}
			placed.push(node);
		});

		return all_placed && overlappingPairs(nodes, 0).filter(([a, b]) => !(fixed(a) && fixed(b))).length === 0;
	}

	/** Distance in hops from the start node over the drawn links (undirected); a node with no path has no entry. */
	function distances(ids, links, start) {
		const adjacent = new Map(ids.map(id => [id, []]));
		links.forEach(link => {
			if (adjacent.has(link.source) && adjacent.has(link.target)) {
				adjacent.get(link.source).push(link.target);
				adjacent.get(link.target).push(link.source);
			}
		});
		const dist = new Map([[start, 0]]);
		const queue = [start];
		while (queue.length) {
			const id = queue.shift();
			adjacent.get(id)?.forEach(next => {
				if (!dist.has(next)) {
					dist.set(next, dist.get(id) + 1);
					queue.push(next);
				}
			});
		}
		return dist;
	}

	/**
	 * The start order of the nodes (model §12.1 "Deterministic layout", 2.90): the label of the node (§12.2), then its hardware ID (`chassis_id`), then its kind (`type`). A group node or a Junction
	 * has the key of its parent (`parent`, an id of `by_id`) and then its port (the Junction: the name of the port; a group node: none), after the parent. NOT the node id: a reset of the stand gives
	 * the same data new ids, and the order, and with it the first layout, must not change. Returns a negative number, 0 or a positive number. Ties (the same label, hardware ID and kind) keep
	 * the order of the list (Array.prototype.sort is stable); the ids are used last, only for that case.
	 */
	function compareNodes(a, b, by_id) {
		const text = value => String(value ?? '');
		const key = node => {
			const parent = (node.type === 'group' || node.type === 'junction') && by_id ? by_id.get(String(node.parent)) : null;
			const base = parent || node;
			return [text(base.label), text(base.chassis_id), text(base.type), parent ? (node.type === 'group' ? '1' : '2') : '0', parent ? (node.type === 'junction' ? text(node.junction?.port_name ?? node.name) : '') : ''];
		};
		const x = key(a);
		const y = key(b);
		for (let i = 0; i < x.length; i++) {
			if (x[i] !== y[i]) {
				return x[i] < y[i] ? -1 : 1;
			}
		}

		return 0;
	}

	// ---- the tree: the layout with a focus host (§12.10 item 23) ----
	// the room between the label of an upper node and the middle of a lower node of a row on two heights: its line passes there
	const LINE_ROOM = 10;
	const TREE_ROW_GAP = 70;
	// a row on two heights: the lines that bend into it need to be steep
	const TREE_ROW_GAP_WIDE = 160;
	const TREE_ROW_GAP_MAX = 200;
	const TREE_COLUMNS = 5;
	const FRAME_PAD = 8;

	/** The least x of each item of a row from the first one, when all stand on one height. */
	function rowOffsets(items) {
		const offsets = [0];
		for (let i = 1; i < items.length; i++) {
			offsets.push(offsets[i - 1] + (items[i - 1].box.w + items[i].box.w) / 2 + BOX_GAP);
		}
		return offsets;
	}

	/** The x of the items of one row, in their order: each as near to its wish as the gaps allow (least squares, x nondecreasing: the adjacent blocks in the wrong order are pooled). */
	function spreadRow(items, wishes, offsets = rowOffsets(items)) {
		const blocks = [];
		items.forEach((item, i) => {
			blocks.push({sum: wishes[i] - offsets[i], count: 1});
			while (blocks.length > 1) {
				const last = blocks[blocks.length - 1];
				const before = blocks[blocks.length - 2];
				if (before.sum / before.count <= last.sum / last.count) {
					break;
				}
				before.sum += last.sum;
				before.count += last.count;
				blocks.pop();
			}
		});
		let i = 0;
		blocks.forEach(block => {
			for (let k = 0; k < block.count; k++, i++) {
				items[i].x = block.sum / block.count + offsets[i];
			}
		});
	}

	/**
	 * The members of a leaf group in the order of the parent's local port (§12.8), natural: 1/1/2 before 1/1/10; one without a port last, then by id. `links` are the links of the view
	 * (a member has one that is not superseded). The frame of the tree and the table of the panel use this order. Returns [{id, local, remote}].
	 */
	function groupOrder(member_ids, links) {
		const natural = (a, b) => String(a).localeCompare(String(b), undefined, {numeric: true});
		const rows = member_ids.map(String).map(id => {
			const link = links.find(candidate => ['physical_link', 'device_link'].includes(candidate.type) && !candidate.superseded_at
				&& (String(candidate.source) === id || String(candidate.target) === id));
			const leaf_is_source = link && String(link.source) === id;
			return {id, local: (link ? (leaf_is_source ? link.target_port : link.source_port) : null) ?? null,
				remote: (link ? (leaf_is_source ? link.source_port : link.target_port) : null) ?? null};
		});
		return rows.sort((a, b) => (a.local === null) - (b.local === null) || natural(a.local ?? '', b.local ?? '') || natural(a.id, b.id));
	}

	/** The nodes that may stand lower go between their siblings (the run of nodes with the same nodes above), so that their lines run nearly straight down between two labels. */
	function interleave(row, may, above) {
		const parents = item => above.get(item).map(parent => parent.id).join(' ');
		for (let start = 0, end = 0; start < row.length; start = end) {
			while (end < row.length && parents(row[end]) === parents(row[start])) {
				end++;
			}
			const run = row.slice(start, end);
			const small = run.filter(may);
			const other = run.filter(item => !may(item));
			const gaps = Math.max(other.length - 1, 1);
			const mixed = [];
			other.forEach((item, i) => {
				mixed.push(item);
				mixed.push(...small.filter((leaf, k) => k % gaps === i && (i < other.length - 1 || other.length === 1)));
			});
			row.splice(start, run.length, ...(other.length ? mixed : small));
		}
	}

	/**
	 * A row of the tree that is wider than `max_width` (§12.10 item 23): the small nodes that have no node below them (`may`) stand alternately on a second height, `drop` px lower, so that
	 * their labels need half the width: a lower node stands between two labels of the upper height, and the lines to it pass between them. `above` are the parents of each item, `obstacles`
	 * the nodes that the lines to the lower nodes must not cross (the row of the parents). Sets x of the items and `low` of the lower ones; returns the drop (0: the row stays on one height).
	 */
	function staggerRow(row, may, above, obstacles, y, max_width) {
		const width = () => row[row.length - 1].x + row[row.length - 1].box.w / 2 - row[0].x + row[0].box.w / 2;
		row.forEach(item => {
			item.low = false;
			item.y = y;
		});
		if (width() <= max_width) {
			return 0;
		}
		interleave(row, may, above);
		const mean = list => list.reduce((sum, item) => sum + item.x, 0) / list.length;
		const wishes = row.map(item => (above.get(item).length ? mean(above.get(item)) : item.x));
		const top = Math.min(...row.map(item => item.box.top));
		// the lower height is under every label of the upper one
		const drop = Math.max(...row.map(item => item.box.bottom)) + BOX_GAP - top;
		// the width of the row when every node is as near to the next one as it may
		let least = () => 0;
		const place = () => {
			const offsets = [0];
			for (let i = 1; i < row.length; i++) {
				const a = row[i - 1];
				const b = row[i];
				// between a lower and an upper node only the upper one and the line to the lower one need room
				let offset = offsets[i - 1] + (a.low === b.low ? (a.box.w + b.box.w) / 2 + BOX_GAP : (a.low ? b.box.w : a.box.w) / 2 + BOX_GAP);
				// the node before on the same height
				for (let k = i - 2; k >= 0; k--) {
					if (row[k].low === b.low) {
						offset = Math.max(offset, offsets[k] + (row[k].box.w + b.box.w) / 2 + BOX_GAP);
						break;
					}
				}
				offsets.push(offset);
			}
			least = () => offsets[offsets.length - 1] + (row[0].box.w + row[row.length - 1].box.w) / 2;
			spreadRow(row, wishes, offsets);
			// still too wide: the nodes come nearer to each other, only as much as needed (the wishes drawn to their middle)
			if (width() > max_width) {
				const middle = mean(wishes.map(x => ({x})));
				const drawn = part => spreadRow(row, wishes.map(x => middle + (x - middle) * part), offsets);
				let [fits, not] = [0, 1];
				for (let i = 0; i < 12; i++) {
					const part = (fits + not) / 2;
					drawn(part);
					[fits, not] = width() > max_width ? [fits, part] : [part, not];
				}
				drawn(fits);
			}
			row.forEach(item => {
				item.y = y + (item.low ? drop : 0);
			});
		};
		// the line to a lower node bends above the labels of the row and goes straight down between two of them (knee); its first part must pass the nodes of the row above
		const knee = item => ({x: item.x, y: y + top - BOX_GAP});
		const clear = () => row.filter(item => item.low).every(item => above.get(item).every(parent => obstacles.every(other => other === parent
			|| !segmentHitsBox(parent, knee(item), other.x - other.box.w / 2, other.x + other.box.w / 2, other.y + other.box.top, other.y + other.box.bottom))));
		place();
		// one after the other, from the widest
		[...row].filter(may).sort((a, b) => b.box.w - a.box.w || row.indexOf(a) - row.indexOf(b)).forEach(item => {
			const i = row.indexOf(item);
			if (least() <= max_width || row[i - 1]?.low || row[i + 1]?.low) {
				return;
			}
			const before = least();
			item.low = true;
			place();
			if (!(least() < before && clear())) {
				item.low = false;
				place();
			}
		});
		row.forEach(item => {
			item.rise = item.low ? item.y - knee(item).y : 0;
		});
		return row.some(item => item.low) ? drop : 0;
	}

	/**
	 * The tree with a focus host: row 0 the focus host, row n the nodes at distance n, a node under its parent (with several parents: their mean place), the nodes without a path in the last row;
	 * the order in a row by the barycentre of the neighbors on the rows next to it. The members of an unfolded group (`groups`: [{parent, members}], the members in the order in which they stand: `groupOrder`) stand in rows of at most 5 and straight columns in one frame, under
	 * the parent. Sets x, y of the nodes (the focus host at `top`). Returns {frames: [{parent, x, y, width, height}], bends: the bend of each link of `links` (0: a straight line; else the line
	 * joins two nodes of one row and would pass through a node between them: the offset of its middle for `curve`; a line to a node on the lower height of its row: the knee for `curve`), rows}.
	 * A row wider than `max_width`: its small nodes with nothing below stand alternately on two heights (`staggerRow`).
	 */
	function placeTree(nodes, links, focus_id, top, groups = [], max_width = Infinity) {
		const by_id = new Map(nodes.map(node => [node.id, node]));
		const dist = distances(nodes.map(node => node.id), links, focus_id);
		const lost = Math.max(0, ...dist.values()) + 1;
		const block_of = new Map();
		const items = [];
		groups.forEach(group => {
			const members = group.members.map(id => by_id.get(id)).filter(node => node !== undefined && !block_of.has(node.id));
			if (!members.length || !by_id.has(group.parent)) {
				return;
			}
			const columns = Math.min(TREE_COLUMNS, members.length);
			const lines = Math.ceil(members.length / TREE_COLUMNS);
			const cell_w = Math.max(...members.map(node => node.box.w)) + BOX_GAP;
			const cell_h = Math.max(...members.map(node => node.box.h)) + 3 * BOX_GAP;
			const box = {
				w: columns * cell_w + 2 * FRAME_PAD,
				top: Math.min(...members.map(node => node.box.top)) - FRAME_PAD,
				bottom: (lines - 1) * cell_h + Math.max(...members.map(node => node.box.bottom)) + FRAME_PAD
			};
			const item = {id: 'block:' + group.parent, block: {parent: group.parent, members, columns, cell_w, cell_h}, box, parents: [group.parent]};
			members.forEach(node => block_of.set(node.id, item));
			items.push(item);
		});
		const item_of = id => block_of.get(id) ?? by_id.get(id);
		nodes.filter(node => !block_of.has(node.id)).forEach(node => items.push(node));

		const above = new Map(items.map(item => [item, []]));
		const below = new Map(items.map(item => [item, []]));
		const row_of = item => item.block ? (dist.has(item.block.parent) ? dist.get(item.block.parent) + 1 : lost) : (dist.get(item.id) ?? lost);
		const rows = [];
		items.forEach(item => {
			const row = row_of(item);
			(rows[row] ??= []).push(item);
		});
		links.forEach(link => {
			if (!by_id.has(link.source) || !by_id.has(link.target)) {
				return;
			}
			const a = item_of(link.source);
			const b = item_of(link.target);
			const step = row_of(b) - row_of(a);
			if (step === 1) {
				below.get(a).push(b);
				above.get(b).push(a);
			}
			else if (step === -1) {
				below.get(b).push(a);
				above.get(a).push(b);
			}
		});
		const filled = rows.filter(row => row !== undefined);
		// the start order does not depend on the order of the data (compareNodes); the order of the blocks is that of their parents
		const key = item => item.block ? by_id.get(item.block.parent) : item;
		filled.forEach(row => {
			row.sort((a, b) => compareNodes(key(a), key(b), by_id) || (a.block ? 1 : 0) - (b.block ? 1 : 0));
			row.forEach(item => {
				item.x = undefined;
			});
			spreadRow(row, row.map(() => 0));
		});
		const mean = list => list.reduce((sum, item) => sum + item.x, 0) / list.length;
		const arrange = (row, neighbors) => {
			const wishes = new Map(row.map(item => [item, neighbors.get(item).length ? mean(neighbors.get(item)) : item.x]));
			const before = new Map(row.map((item, i) => [item, i]));
			row.sort((a, b) => (wishes.get(a) - wishes.get(b)) || (before.get(a) - before.get(b)));
			spreadRow(row, row.map(item => wishes.get(item)));
		};
		for (let pass = 0; pass < 3; pass++) {
			filled.slice(1).forEach(row => arrange(row, above));
			filled.slice(0, -1).reverse().forEach(row => arrange(row, below));
		}
		filled.slice(1).forEach(row => arrange(row, above));

		let y = top.y;
		let previous = null;
		// a node may stand on the lower height: small, nothing below it, no line in its row
		const same_row = new Set(links.filter(link => by_id.has(link.source) && by_id.has(link.target) && row_of(item_of(link.source)) === row_of(item_of(link.target)))
			.flatMap(link => [item_of(link.source), item_of(link.target)]));
		const may = item => !item.block && item.size === 'small' && above.get(item).length === 1 && !below.get(item).length && !same_row.has(item);
		let drop = 0;
		let staggered = 0;
		filled.forEach(row => {
			if (previous !== null) {
				// a flat line to a far node runs along its row: the rows stand farther apart when the lines are long
				const reach = Math.max(0, ...row.flatMap(item => above.get(item).map(parent => Math.abs(parent.x - item.x))));
				y += Math.max(...previous.map(item => item.box.bottom + (item.low ? drop : 0))) + Math.min(TREE_ROW_GAP_MAX, Math.max(row.reduce((sum, item) => sum + item.box.w + BOX_GAP, 0) > max_width ? TREE_ROW_GAP_WIDE : TREE_ROW_GAP, reach * 0.15))
					- Math.min(...row.map(item => item.box.top));
			}
			drop = staggerRow(row, may, above, previous ?? [], y, max_width);
			if (drop) {
				staggered = filled.indexOf(row);
			}
			previous = row;
		});

		// a row on two heights may reach out on one side of the rows above it: they move over it together, only as far as needed (their lines between each other stay)
		const above_rows = filled.slice(0, staggered).flat();
		if (above_rows.length) {
			const left = list => Math.min(...list.map(item => item.x - item.box.w / 2));
			const right = list => Math.max(...list.map(item => item.x + item.box.w / 2));
			const rest = filled.slice(staggered).flat();
			const [least_move, most_move] = [left(rest) - left(above_rows), right(rest) - right(above_rows)].sort((a, b) => a - b);
			const move = Math.min(most_move, Math.max(least_move, 0));
			above_rows.forEach(item => {
				item.x += move;
			});
		}

		const focus_shift = top.x - (by_id.get(focus_id)?.x ?? 0);
		items.forEach(item => {
			item.x += focus_shift;
		});

		const frames = [];
		items.filter(item => item.block).forEach(item => {
			const {members, columns, cell_w, cell_h, parent} = item.block;
			members.forEach((node, i) => {
				const line = Math.floor(i / TREE_COLUMNS);
				node.x = item.x - columns * cell_w / 2 + cell_w / 2 + (i % TREE_COLUMNS) * cell_w;
				node.y = item.y + line * cell_h;
			});
			frames.push({parent, x: item.x - item.box.w / 2, y: item.y + item.box.top, width: item.box.w, height: item.box.bottom - item.box.top});
		});

		const bends = links.map(link => {
			const a = by_id.get(link.source);
			const b = by_id.get(link.target);
			if (!a || !b || a === b) {
				return 0;
			}
			if (a.y !== b.y) {
				const end = b.rise && b.y > a.y ? 'target' : (a.rise && a.y > b.y ? 'source' : null);
				return end === null ? 0 : {end, rise: end === 'target' ? b.rise : a.rise};
			}
			let need = 0;
			nodes.forEach(node => {
				if (node === a || node === b || node.y !== a.y) {
					return;
				}
				const u = (node.x - a.x) / (b.x - a.x);
				if (u > 0 && u < 1) {
					const v = Math.min(0.9, Math.max(0.1, u));
					need = Math.max(need, (node.shape_h / 2 + 14) / (4 * v * (1 - v)));
				}
			});
			// upwards, away from the labels (they are under the nodes)
			return need === 0 ? 0 : (b.x > a.x ? -need : need);
		});

		return {frames, bends, rows: filled.length};
	}

	/**
	 * The leaves of an unfolded group on an arc around the parent (§12.8, 2.72): in the largest free angle between the other lines of the parent (`other_angles`: the angles, in radians, of
	 * its lines to the nodes that are not in the group), in the given order (the caller orders them by the parent's local port); the radius grows until they fit. Returns [{node, x, y}].
	 */
	function arcPlace(parent, leaves, other_angles) {
		const TWO = 2 * Math.PI;
		const norm = a => ((a % TWO) + TWO) % TWO;
		// an obstacle is an angle (a line) or {angle, half}: the angle of a node and the half of the angle that its box covers; they are merged into the free angles between them
		const intervals = other_angles.map(o => (typeof o === 'number' ? {angle: o, half: 0.06} : {angle: o.angle, half: Math.max(o.half, 0.06)}))
			.map(o => [norm(o.angle - o.half), o.half * 2]).sort((x, y) => x[0] - y[0]);
		let centre = -Math.PI / 2;      // no other line: the arc is above the parent
		let gap = TWO;
		if (intervals.length) {
			// the free gap after each obstacle, up to the start of the next obstacle (the ones that overlap leave no gap)
			gap = 0;
			intervals.forEach(([start, length], i) => {
				const end = start + length;
				let free_until = i + 1 < intervals.length ? intervals[i + 1][0] : intervals[0][0] + TWO;
				// a later obstacle that starts before this one ends: the gap is between this end and the next start that is after it
				for (let k = i + 1; k < intervals.length + 1 && free_until < end; k++) {
					free_until = k + 1 < intervals.length ? intervals[k + 1][0] : intervals[0][0] + TWO;
				}
				if (free_until - end > gap) {
					gap = free_until - end;
					centre = end + gap / 2;
				}
			});
		}
		const span = Math.min(gap * 0.9, TWO * 0.9);
		const biggest = Math.max(...leaves.map(node => Math.max(node.box.w, node.box.h)));
		const minimum = Math.max(parent.box.w, parent.box.h) / 2 + biggest / 2 + 36;
		// §12.8 "Angle slots" (2.85): each leaf has its own slot of the arc, in the order of the leaves. For a radius, a number of rows (1; 2: the leaves alternate between the radius and the radius
		// + ROW_STEP) and the start angle: the leaves one after the other along the arc, each at the first angle where its box (the shape and the label) is clear of the parent and of every leaf
		// placed before, the line from the parent to it does not touch the box of a leaf placed before, and the line to a leaf placed before does not touch its box. So the slot of a leaf is as
		// wide as its box needs at its radius, and the line to an outer-row leaf passes between two inner-row leaves; no leaf line crosses another leaf of the arc. Returns the angle that they use.
		const LINE_GAP = 3;
		const grown = (node, gap) => ({left: node.x - node.box.w / 2 - gap, right: node.x + node.box.w / 2 + gap, top: node.y + node.box.top - gap, bottom: node.y + node.box.bottom + gap});
		const touches = (leaf, box) => segmentHitsBox(parent, leaf, box.left, box.right, box.top, box.bottom);
		const layout = (radius, start, rows) => {
			let angle = start;
			leaves.forEach((node, i) => {
				const r = radius + (rows === 2 && i % 2 === 1 ? ROW_STEP : 0);
				for (let guard = 0; guard < 4000; guard++) {
					node.x = parent.x + Math.cos(angle) * r;
					node.y = parent.y + Math.sin(angle) * r;
					const mine = grown(node, LINE_GAP);
					if (!leaves.slice(0, i).some(before => overlaps(node, before, BOX_GAP) || touches(node, grown(before, LINE_GAP)) || touches(before, mine)) && !overlaps(node, parent, BOX_GAP)) {
						break;
					}
					angle += 1.5 / r;
				}
			});
			return angle - start;
		};
		// §12.8, 2.74 "Arc size": 1. one row, the radius up to RADIUS_MAX, in the free angle; 2. two rows (r and r + ROW_STEP), in the free angle; 3. the angle widens on both sides of its centre
		// until they fit at RADIUS_MAX (the nodes in it move out, the lines of the leaves may cross the other lines of the parent); only when even the whole circle is not enough, the radius grows
		let rows = 1;
		let radius = minimum;
		let width = span;
		let used = layout(radius, centre - width / 2, 1);
		while (used > width && radius + 12 <= RADIUS_MAX) {
			radius += 12;
			used = layout(radius, centre - width / 2, 1);
		}
		if (used > width) {
			rows = 2;
			radius = minimum;
			used = layout(radius, centre - width / 2, 2);
			while (used > width && radius + 12 <= RADIUS_MAX) {
				radius += 12;
				used = layout(radius, centre - width / 2, 2);
			}
		}
		const free_angle_used = width;
		while (used > width && width < TWO * 0.95) {
			width = Math.min(TWO * 0.95, width + 0.05);
			used = layout(radius, centre - width / 2, rows);
		}
		while (used > width && radius < 1500) {
			radius += 24;
			used = layout(radius, centre - width / 2, rows);
		}
		// centred in the angle: a second layout from the middle of what they use (the final layout is the one that is returned)
		layout(radius, centre - used / 2, rows);

		const placed = leaves.map(node => ({node, x: node.x, y: node.y}));
		placed.info = {free_angle: gap, rows, span: used, radius: rows === 2 ? radius + ROW_STEP : radius, widened: used > free_angle_used + 1e-9};

		return placed;
	}

	/**
	 * Moves the nodes that are in the way of an arc out of its sector (§12.8: "other nodes in the way move away"): a node that is nearer to the parent than the leaves are, and whose angle (with
	 * the angle that its box covers) is inside the sector of the leaves, is turned about the parent to the nearest edge of the sector, at the same distance. Fixed nodes (fx) stay. Returns the nodes that were moved.
	 */
	function clearSector(parent, leaves, others) {
		const TWO = 2 * Math.PI;
		const angle_of = node => Math.atan2(node.y - parent.y, node.x - parent.x);
		const mean = Math.atan2(leaves.reduce((s, n) => s + Math.sin(angle_of(n)), 0), leaves.reduce((s, n) => s + Math.cos(angle_of(n)), 0));
		const rel = a => Math.atan2(Math.sin(a - mean), Math.cos(a - mean));      // the angle from the middle of the arc, -π..π
		const reach = Math.max(...leaves.map(n => Math.hypot(n.x - parent.x, n.y - parent.y)));
		const low = Math.min(...leaves.map(n => rel(angle_of(n))));
		const high = Math.max(...leaves.map(n => rel(angle_of(n))));
		const moved = [];
		others.forEach(node => {
			if (node === parent || leaves.includes(node) || (node.fx !== undefined && node.fx !== null)) {
				return;
			}
			const distance = Math.hypot(node.x - parent.x, node.y - parent.y);
			if (distance > reach + Math.hypot(node.box.w, node.box.h) / 2) {
				return;
			}
			const half = Math.asin(Math.min(0.99, (Math.hypot(node.box.w, node.box.h) / 2 + BOX_GAP) / Math.max(distance, 1)));      // the angle that the box covers (its corner)
			const angle = rel(angle_of(node));
			if (angle + half < low || angle - half > high) {
				return;
			}
			// to the nearer edge of the sector, outside it by the angle that the box covers
			const target = (angle - low) < (high - angle) ? low - half - 0.1 : high + half + 0.1;
			node.x = parent.x + distance * Math.cos(mean + target);
			node.y = parent.y + distance * Math.sin(mean + target);
			moved.push(node);
		});

		return moved;
	}

	/**
	 * Room for the labels of the LAG bundles (§12.3, 2.73) in a layout that the collision step has made: a bundle whose label has no free point on its line (every point between 30 % and 70 %
	 * touches a node box or a label placed before) is stretched: a node that is on the line (not an end, not fixed) moves 18 px across the line, away from it; with none, the node at one end that is not fixed moves 14 px away from the other end along
	 * the line; the collision step makes room for it, and the labels are tried again (up to `rounds` times). `bundles` = [{a, b, width, index, count, mark, mark_only}] (2.102: `lines` = every drawn line {a, b, index, count}, a mark keeps off the lines other than its own; 2.101: `mark` = the line has a warning mark, `mark_only` = it has no label: a link with a mark; a and b are node objects, the line is as G.curve draws it). Returns true when every
	 * label has a free point.
	 */
	function makeLabelRoom(nodes, bundles, bounds, rounds = 60, lines = []) {
		const fixed = node => node.fx !== undefined && node.fx !== null;
		for (let round = 0; round < rounds; round++) {
			const boxes = nodes.map(node => ({left: node.x - node.box.w / 2, right: node.x + node.box.w / 2, top: node.y + node.box.top, bottom: node.y + node.box.bottom}));
			const placed = [];
			let blocked = 0;
			// `width`: the width of what has no free point (a label, or the mark)
			const stretch = (a, b, width, index, count) => {
				blocked++;
				const length = Math.hypot(b.x - a.x, b.y - a.y) || 1;
				const ux = (b.x - a.x) / length;
				const uy = (b.y - a.y) / length;
				// a node (not an end of the bundle) on the part of the line where the label could be: it is moved away from the line, across it (a node that is fixed stays)
				const in_the_way = nodes.find(node => node !== a && node !== b && !fixed(node) && [0.3, 0.4, 0.5, 0.6, 0.7].some(u => {
					const point = curve(a, b, index, count).at(u);
					return point.x > node.x - node.box.w / 2 - width / 2 && point.x < node.x + node.box.w / 2 + width / 2 && point.y > node.y + node.box.top - 8 && point.y < node.y + node.box.bottom + 14;
				}));
				if (in_the_way) {
					const side = Math.sign((in_the_way.x - a.x) * -uy + (in_the_way.y - a.y) * ux) || 1;
					in_the_way.x += -uy * side * 18;
					in_the_way.y += ux * side * 18;
				}
				else if (!fixed(b)) {
					b.x += ux * 14;
					b.y += uy * 14;
				}
				else if (!fixed(a)) {
					a.x -= ux * 14;
					a.y -= uy * 14;
				}
			};
			// 2.101: a line with a warning mark makes room for it as for a label: the labels first, then the marks (the page places the marks after the labels as well)
			bundles.filter(({mark_only}) => !mark_only).forEach(({a, b, width, index, count}) => {
				const place = placeLabel(curve(a, b, index, count).at, width, [...boxes, ...placed]);
				placed.push(place.box);
				if (!place.free) {
					stretch(a, b, width, index, count);
				}
			});
			bundles.filter(({mark}) => mark).forEach(({a, b, index, count}) => {
				const place = placeMark(curve(a, b, index, count).at, placed, 0.01, otherCurves(lines, a, b, index, count), boxes);
				placed.push(place.box);
				if (!place.free) {
					stretch(a, b, markRoom(), index, count);
				}
			});
			if (blocked === 0) {
				return true;
			}
			resolveOverlaps(nodes, bounds);
		}

		return false;
	}

	/**
	 * No line through a node (§12.1, 2.84). `lines`: [{a, b, index, count}], the drawn lines (a, b: node objects with x, y, box; index and count give the parallel curve, §12.3).
	 * A line crosses a node that is not one of its ends when the line (as a polyline of 16 pieces) enters the box of the node (the box grown by `margin`).
	 */
	function segmentHitsBox(p, q, left, right, top, bottom) {
		let t0 = 0;
		let t1 = 1;
		const dx = q.x - p.x;
		const dy = q.y - p.y;
		for (const [d, r] of [[-dx, p.x - left], [dx, right - p.x], [-dy, p.y - top], [dy, bottom - p.y]]) {
			if (d === 0) {
				if (r < 0) {
					return false;
				}
			}
			else {
				const t = r / d;
				if (d < 0) {
					t0 = Math.max(t0, t);
				}
				else {
					t1 = Math.min(t1, t);
				}
			}
		}
		return t0 <= t1;
	}

	function lineCrossesNode(line, node, margin = 2, points = null) {
		if (node === line.a || node === line.b) {
			return false;
		}
		const left = node.x - node.box.w / 2 - margin;
		const right = node.x + node.box.w / 2 + margin;
		const top = node.y + node.box.top - margin;
		const bottom = node.y + node.box.bottom + margin;
		if (line.bend && typeof line.bend === 'object') {
			const {knee} = kneeLine(line.a, line.b, line.bend);
			return segmentHitsBox(line.a, knee, left, right, top, bottom) || segmentHitsBox(knee, line.b, left, right, top, bottom);
		}
		if (line.count === 1) {
			// a straight line: the box of the line is away from the box of the node (most pairs), or the one segment decides
			const a = line.a;
			const b = line.b;
			if ((a.x < left && b.x < left) || (a.x > right && b.x > right) || (a.y < top && b.y < top) || (a.y > bottom && b.y > bottom)) {
				return false;
			}

			return segmentHitsBox(a, b, left, right, top, bottom);
		}
		// a quick reject: the distance of the middle of the box to the chord is more than half of the box diagonal plus the bend of a parallel line (the curve is `offset` off the chord, 16 px a step)
		const bend = Math.abs(line.index - (line.count - 1) / 2) * 16 + 1;
		const cx = node.x;
		const cy = node.y + (node.box.top + node.box.bottom) / 2;
		const dx = line.b.x - line.a.x;
		const dy = line.b.y - line.a.y;
		const length2 = dx * dx + dy * dy;
		const t = length2 > 0 ? Math.max(0, Math.min(1, ((cx - line.a.x) * dx + (cy - line.a.y) * dy) / length2)) : 0;
		// (Math.sqrt of the squares, not Math.hypot: hypot is several times slower, and this test runs hundreds of thousands of times in an unfold)
		const near_x = cx - (line.a.x + t * dx);
		const near_y = cy - (line.a.y + t * dy);
		const reach = Math.sqrt(node.box.w * node.box.w + (node.box.bottom - node.box.top) * (node.box.bottom - node.box.top)) / 2 + margin + bend + 2;
		if (near_x * near_x + near_y * near_y > reach * reach) {
			return false;
		}
		// a straight line (one line between the two nodes): its 16 pieces are one segment. A parallel line: the 16 pieces of the quadratic curve of `curve`, computed here with no objects made (this
		// is the hot spot of every layout pass: an unfold of a group of 15 devices calls it some hundred thousand times)
		if (line.count === 1) {
			return segmentHitsBox(line.a, line.b, left, right, top, bottom);
		}
		const s = line.a;
		const e = line.b;
		const length = Math.sqrt(length2) || 1;
		const offset = (line.index - (line.count - 1) / 2) * 16;
		const bx = (s.x + e.x) / 2 + (-dy / length) * offset * 2;
		const by = (s.y + e.y) / 2 + (dx / length) * offset * 2;
		let px = s.x;
		let py = s.y;
		const p = {x: 0, y: 0};
		const q = {x: 0, y: 0};
		for (let i = 1; i <= 16; i++) {
			const u = i / 16;
			q.x = (1 - u) * (1 - u) * s.x + 2 * (1 - u) * u * bx + u * u * e.x;
			q.y = (1 - u) * (1 - u) * s.y + 2 * (1 - u) * u * by + u * u * e.y;
			p.x = px;
			p.y = py;
			if (segmentHitsBox(p, q, left, right, top, bottom)) {
				return true;
			}
			px = q.x;
			py = q.y;
		}
		return false;
	}

	/** The (line, node) pairs where a line passes through a node that is not its end: [{line, node}] */
	function linesThrough(nodes, lines, margin = 0) {
		const out = [];
		lines.forEach(line => nodes.forEach(node => {
			if (lineCrossesNode(line, node, margin)) {
				out.push({line, node});
			}
		}));

		return out;
	}

	/**
	 * A node that a line crosses is moved off the line (§12.1 "No line through a node", 2.84): turned about the nearer end of the line (1 to 2.2 times as far), else moved across the line, to
	 * the nearest place where its box is free of every other box, it is crossed by no line, and its own lines cross no other node. When the node can not be moved (fixed, or no such place),
	 * an end of the line is turned about the other end instead, with the same conditions. A node that is fixed (`fx`) stays. When no place is free of every crossing, the place with fewer
	 * crossings than now is taken (for the crossed node), else nothing moves. The pairs are taken again after each move.
	 *
	 * @return {number}  the number of nodes that were moved
	 */
	function clearThroughLines(nodes, lines, bounds, limit = 40, obstacles = [], effort = 1, seed_start = 20840) {
		const fixed = node => node.fx !== undefined && node.fx !== null;
		const own = new Map();
		lines.forEach(line => {
			[line.a, line.b].forEach(node => own.set(node, [...(own.get(node) ?? []), line]));
		});
		// the group node of a folded leaf group is a satellite of its parent: it moves with the parent (the parent's group line keeps its length)
		const satellites = new Map();
		nodes.forEach(node => {
			if (node.type !== 'group') {
				return;
			}
			const neighbors = new Set((own.get(node) ?? []).map(line => (line.a === node ? line.b : line.a)));
			if (neighbors.size === 1) {
				const [parent] = neighbors;
				satellites.set(parent, [...(satellites.get(parent) ?? []), node]);
			}
		});
		const member_lists = new Map();
		const members = mover => {
			let list = member_lists.get(mover);
			if (list === undefined) {
				list = [mover, ...(satellites.get(mover) ?? [])];
				member_lists.set(mover, list);
			}

			return list;
		};
		let budget = 3000 * effort;      // the number of places that are tried in one call: the call ends in a few tens of milliseconds also when nothing can be solved
		// the number of crossings of a mover (and its satellites); `limit`: the count is only needed below it, so the sum stops there (what is returned is then `limit` or more, never a smaller number)
		const scoreOne = (node, limit) => {
			let count = 0;
			for (const line of lines) {
				if (lineCrossesNode(line, node) && ++count >= limit) {
					return count;
				}
			}
			for (const line of own.get(node) ?? []) {
				for (const other of nodes) {
					if (lineCrossesNode(line, other) && ++count >= limit) {
						return count;
					}
				}
			}

			return count;
		};
		const score = (node, limit = Infinity) => {
			budget--;
			let sum = 0;
			for (const member of members(node)) {
				sum += scoreOne(member, limit - sum);
				if (sum >= limit) {
					break;
				}
			}

			return sum;
		};
		const insideOne = node => node.x >= bounds.padding + node.box.w / 2 && node.x <= bounds.width - bounds.padding - node.box.w / 2
			&& node.y >= bounds.padding - node.box.top && node.y <= bounds.height - bounds.padding - node.box.bottom;
		const inside = node => members(node).every(insideOne);
		// the places of a mover and its satellites are set together
		const place = (mover, x, y, origin) => {
			const dx = x - origin[0][0];
			const dy = y - origin[0][1];
			members(mover).forEach((member, i) => {
				member.x = origin[i][0] + dx;
				member.y = origin[i][1] + dy;
			});
		};
		// the labels of the LAG bundles (`obstacles`: [{box: {left, right, top, bottom}, owners: [a, b]}]) are in the way too: a node is not moved onto a label (the ends of a bundle carry their label with them)
		const freeOne = node => {
			const left = node.x - node.box.w / 2;
			const right = node.x + node.box.w / 2;
			const top = node.y + node.box.top;
			const bottom = node.y + node.box.bottom;
			for (const other of nodes) {
				if (other !== node && left - BOX_GAP < other.x + other.box.w / 2 && other.x - other.box.w / 2 < right + BOX_GAP
					&& top - BOX_GAP < other.y + other.box.bottom && other.y + other.box.top < bottom + BOX_GAP) {
					return false;
				}
			}
			for (const {box, owners} of obstacles) {
				if (!owners.includes(node) && left < box.right + 2 && box.left - 2 < right && top < box.bottom + 2 && box.top - 2 < bottom) {
					return false;
				}
			}

			return true;
		};
		const free = node => members(node).every(freeOne);
		const moved = new Set();
		const gave_up = new Set();      // "line index|node": the pairs that could not be solved in this call
		// Moves `mover` (turned about `pivot`, then across `across`'s line) to a place with no crossing at all; `ok` is the extra condition of the pair. Returns true when it moved.
		const relocate = (mover, pivot, line, ok, allow_better) => {
			const now = score(mover);
			const origin = members(mover).map(member => [member.x, member.y]);
			const x0 = mover.x;
			const y0 = mover.y;
			const distance = Math.hypot(x0 - pivot.x, y0 - pivot.y);
			const angle = Math.atan2(y0 - pivot.y, x0 - pivot.x);
			let best = null;
			const candidate = (x, y) => {
				place(mover, x, y, origin);
				if (!inside(mover) || !free(mover) || !ok()) {
					return false;
				}
				// only a place with no crossing, or (allow_better) with fewer than now and than the best so far, is of use: the count stops there
				const value = score(mover, allow_better ? Math.max(1, Math.min(now, best === null ? Infinity : best.value)) : 1);
				if (value === 0) {
					return true;
				}
				if (allow_better && value < now && (best === null || value < best.value)) {
					best = {x, y, value};
				}

				return false;
			};
			for (const scale of [1, 1.15, 1.3, 1.5, 1.8, 2.2]) {
				for (let k = 1; k <= 90; k++) {
					for (const sign of [1, -1]) {
						const turned = angle + sign * k * 2 * Math.PI / 180;
						if (candidate(pivot.x + distance * scale * Math.cos(turned), pivot.y + distance * scale * Math.sin(turned))) {
							return true;
						}
					}
				}
			}
			const length = Math.hypot(line.b.x - line.a.x, line.b.y - line.a.y) || 1;
			const nx = -(line.b.y - line.a.y) / length;
			const ny = (line.b.x - line.a.x) / length;
			for (let offset = 16; offset <= 240; offset += 16) {
				for (const sign of [1, -1]) {
					if (candidate(x0 + nx * offset * sign, y0 + ny * offset * sign)) {
						return true;
					}
				}
			}
			// the last resort: any free place of the area, the nearest first
			const spots = [];
			for (let x = bounds.padding + mover.box.w / 2; x <= bounds.width - bounds.padding - mover.box.w / 2; x += 20) {
				for (let y = bounds.padding - mover.box.top; y <= bounds.height - bounds.padding - mover.box.bottom; y += 20) {
					spots.push([x, y, (x - x0) ** 2 + (y - y0) ** 2]);
				}
			}
			spots.sort((p, q) => p[2] - q[2]);
			// the nearest 400 places, then every n-th of the others (the whole area is looked at)
			const rest = spots.slice(400);
			const stride = Math.max(1, Math.ceil(rest.length / 300));
			for (const [x, y] of [...spots.slice(0, 400), ...rest.filter((spot, i) => i % stride === 0)]) {
				if (budget <= 0) {
					break;
				}
				if (candidate(x, y)) {
					return true;
				}
			}
			if (best !== null) {
				place(mover, best.x, best.y, origin);

				return true;
			}
			place(mover, x0, y0, origin);

			return false;
		};
		for (let step = 0; step < limit; step++) {
			const pair = linesThrough(nodes, lines, 2).find(({line, node}) => !gave_up.has(lines.indexOf(line) + '|' + nodes.indexOf(node)));
			if (!pair) {
				break;
			}
			if (budget <= 0) {
				break;
			}
			const {line, node} = pair;
			const key = lines.indexOf(line) + '|' + nodes.indexOf(node);
			const end = Math.hypot(node.x - line.a.x, node.y - line.a.y) <= Math.hypot(node.x - line.b.x, node.y - line.b.y) ? line.a : line.b;
			const clear = () => !lineCrossesNode(line, node, 2);
			if (!fixed(node) && relocate(node, end, line, () => true, true)) {
				moved.add(node);
			}
			else if (!fixed(line.a) && relocate(line.a, line.b, line, clear, true)) {
				moved.add(line.a);
			}
			else if (!fixed(line.b) && relocate(line.b, line.a, line, clear, true)) {
				moved.add(line.b);
			}
			else {
				gave_up.add(key);
			}
		}

		// what the search could not solve: the nodes are pushed off the lines a little at a time (the node away from the line, or, when it is fixed, the two ends of the line away from it), the
		// collision step runs after each push; the result is kept only when it has fewer crossings than before
		if (linesThrough(nodes, lines, 2).length > 0) {
			const saved = nodes.map(node => [node.x, node.y]);
			const before = linesThrough(nodes, lines, 2).length;
			for (let round = 0; round < 30; round++) {
				const pairs = linesThrough(nodes, lines, 2);
				if (!pairs.length) {
					break;
				}
				pairs.forEach(({line, node}) => {
					// the point of the line nearest to the middle of the box, and the push away from it
					const c = curve(line.a, line.b, line.index, line.count);
					const cy = node.y + (node.box.top + node.box.bottom) / 2;
					let nearest = c.at(0);
					let distance = Infinity;
					for (let i = 0; i <= 24; i++) {
						const point = c.at(i / 24);
						const d = Math.hypot(node.x - point.x, cy - point.y);
						if (d < distance) {
							distance = d;
							nearest = point;
						}
					}
					let ux = node.x - nearest.x;
					let uy = cy - nearest.y;
					const norm = Math.hypot(ux, uy);
					if (norm < 1) {
						const length = Math.hypot(line.b.x - line.a.x, line.b.y - line.a.y) || 1;
						ux = -(line.b.y - line.a.y) / length;
						uy = (line.b.x - line.a.x) / length;
					}
					else {
						ux /= norm;
						uy /= norm;
					}
					const reach = Math.abs(ux) * node.box.w / 2 + Math.abs(uy) * (node.box.bottom - node.box.top) / 2 + 6;
					const push = Math.max(6, Math.min(40, reach - distance + 4));
					if (!fixed(node)) {
						members(node).forEach(member => {
							member.x += ux * push;
							member.y += uy * push;
						});
						moved.add(node);
					}
					else {
						[line.a, line.b].forEach(end => {
							if (!fixed(end)) {
								end.x -= ux * push / 2;
								end.y -= uy * push / 2;
								moved.add(end);
							}
						});
					}
				});
				nodes.forEach(node => {
					if (!fixed(node)) {
						node.x = Math.max(bounds.padding + node.box.w / 2, Math.min(bounds.width - bounds.padding - node.box.w / 2, node.x));
						node.y = Math.max(bounds.padding - node.box.top, Math.min(bounds.height - bounds.padding - node.box.bottom, node.y));
					}
				});
				resolveOverlaps(nodes, bounds);
			}
			if (linesThrough(nodes, lines, 2).length >= before) {
				nodes.forEach((node, i) => {
					node.x = saved[i][0];
					node.y = saved[i][1];
				});
			}
		}

		// the last step: a random walk with a fixed seed (the same layout gives the same result): a crossed node, or an end of its line, is moved by a random step; the step is kept when the crossings
		// of the moved node do not grow (a step that changes nothing is kept too, so that the nodes can move round each other)
		if (linesThrough(nodes, lines, 2).length > 0) {
			let seed = seed_start;
			const random = () => {
				seed = (seed + 0x6D2B79F5) | 0;
				let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
				t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;

				return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
			};
			const saved = nodes.map(node => [node.x, node.y]);
			const before = linesThrough(nodes, lines, 2).length;
			budget = 4000 * effort;
			// the crossings as a table (line x node): after a step only the lines of the moved node and the node itself change, so only those are computed again (the pairs are in the order of
			// `linesThrough`: by line, then by node). With `linesThrough` of all pairs at every step, a layout of 45 nodes took seconds.
			const line_at = new Map(lines.map((line, i) => [line, i]));
			const node_at = new Map(nodes.map((node, i) => [node, i]));
			const crossing = lines.map(line => nodes.map(node => lineCrossesNode(line, node, 2)));
			const refresh = mover => members(mover).forEach(member => {
				const column = node_at.get(member);
				lines.forEach((line, i) => {
					crossing[i][column] = lineCrossesNode(line, member, 2);
				});
				(own.get(member) ?? []).forEach(line => {
					const row = line_at.get(line);
					nodes.forEach((node, j) => {
						crossing[row][j] = lineCrossesNode(line, node, 2);
					});
				});
			});
			// the list of the crossing pairs is made again only after a kept move (a step that is taken back leaves the table as it was)
			const pairs_of = () => {
				const list = [];
				lines.forEach((line, i) => nodes.forEach((node, j) => {
					if (crossing[i][j]) {
						list.push({line, node});
					}
				}));

				return list;
			};
			let pairs = pairs_of();
			for (let step = 0; step < 600 * effort && budget > 0; step++) {
				if (!pairs.length) {
					break;
				}
				const {line, node} = pairs[Math.floor(random() * pairs.length)];
				const movers = [node, line.a, line.b].filter(candidate => !fixed(candidate));
				if (!movers.length) {
					continue;
				}
				const mover = movers[Math.floor(random() * movers.length)];
				const now = score(mover);
				const origin = members(mover).map(member => [member.x, member.y]);
				const angle = random() * 2 * Math.PI;
				const radius = 12 + random() * 110;
				place(mover, origin[0][0] + Math.cos(angle) * radius, origin[0][1] + Math.sin(angle) * radius, origin);
				if (!inside(mover) || !free(mover) || score(mover, now + 1) > now) {
					place(mover, origin[0][0], origin[0][1], origin);
				}
				else {
					moved.add(mover);
					refresh(mover);
					pairs = pairs_of();
				}
			}
			if (linesThrough(nodes, lines, 2).length >= before) {
				nodes.forEach((node, i) => {
					node.x = saved[i][0];
					node.y = saved[i][1];
				});
			}
		}

		return moved.size;
	}

	/**
	 * A line with one knee (the tree, a node on the lower height of its row): `bend` = {end: 'source' or 'target', rise}: the knee stands `rise` above that end, the last part is straight down. The same
	 * result as `curve`.
	 */
	function kneeLine(s, t, bend) {
		const low = bend.end === 'source' ? s : t;
		const knee = {x: low.x, y: low.y - bend.rise};
		const first = Math.hypot(knee.x - s.x, knee.y - s.y);
		const total = first + Math.hypot(t.x - knee.x, t.y - knee.y) || 1;
		const at = u => {
			const gone = u * total;
			const [a, b, part] = gone < first ? [s, knee, gone / first] : [knee, t, (gone - first) / (total - first || 1)];
			return {x: a.x + (b.x - a.x) * part, y: a.y + (b.y - a.y) * part};
		};

		return {d: `M${s.x},${s.y}L${knee.x},${knee.y}L${t.x},${t.y}`, mid: at(0.5), at, knee};
	}

	/**
	 * A set of parallel links between the same two nodes (§12.3 "Parallel links"): separate curved lines at a fixed distance from each other. For link i of count: the path from s to t
	 * (quadratic curve) and the middle point of the line (for a badge). A single link is a straight line.
	 */
	function curve(s, t, index, count, spacing = 16, bend = 0) {
		if (bend && typeof bend === 'object') {
			return kneeLine(s, t, bend);
		}
		const dx = t.x - s.x;
		const dy = t.y - s.y;
		const length = Math.hypot(dx, dy) || 1;
		const offset = (index - (count - 1) / 2) * spacing + bend;
		const nx = -dy / length;
		const ny = dx / length;
		const cx = (s.x + t.x) / 2 + nx * offset * 2;
		const cy = (s.y + t.y) / 2 + ny * offset * 2;

		return {
			d: count === 1 && !bend ? `M${s.x},${s.y}L${t.x},${t.y}` : `M${s.x},${s.y}Q${cx},${cy} ${t.x},${t.y}`,
			mid: count === 1 && !bend ? {x: (s.x + t.x) / 2, y: (s.y + t.y) / 2} : {x: (s.x + 2 * cx + t.x) / 4, y: (s.y + 2 * cy + t.y) / 4},
			// the point at the fraction u (0..1) of the line, by its parameter (u = 0.5 is `mid`)
			at: u => (count === 1 && !bend
				? {x: s.x + (t.x - s.x) * u, y: s.y + (t.y - s.y) * u}
				: {x: (1 - u) * (1 - u) * s.x + 2 * (1 - u) * u * cx + u * u * t.x, y: (1 - u) * (1 - u) * s.y + 2 * (1 - u) * u * cy + u * u * t.y})
		};
	}

	/**
	 * The width of the label of a LAG bundle (10 px font): ONE function for the place of the label (`placeLabel`), the room that a layout makes for it (`makeLabelRoom`) and (§12.3, 2.79). `measure(text, font)` is the real measure of the page (the same canvas font as the node labels); without it the estimate of `approxMeasure`.
	 */
	function labelWidth(text, measure = approxMeasure) {
		return measure(String(text), 10);
	}

	/**
	 * The place of the label of a LAG bundle on its line (§12.3, 2.73): the point between 30 % and 70 % of the line where the box of the label touches no obstacle (the box of a node with its
	 * label, a label placed before), the one nearest to the middle; the middle when it is free, and also when no point is free (`free` is false then, and the overlap check lists it).
	 *
	 * @param function at   u (0..1) -> {x, y}: the point of the line
	 * @param number   width  the width of the text of the label
	 * @param array    obstacles  [{left, right, top, bottom}] in the coordinates of the line
	 *
	 * @return object  {u, x, y, free, box}; (x, y) is the anchor of the text (middle, baseline), box is the box of the label
	 */
	function placeLabel(at, width, obstacles, step = 0.01) {
		const boxAt = u => {
			const p = at(u);
			// the text is anchored in the middle, its baseline 4 px above the line; a 10 px font: 10 px above the baseline, 3 px below it; a gap of 2 px
			return {u, x: p.x, y: p.y - 4, box: {left: p.x - width / 2 - 2, right: p.x + width / 2 + 2, top: p.y - 4 - 10 - 2, bottom: p.y - 4 + 3 + 2}};
		};
		const touches = box => obstacles.some(o => box.left < o.right && o.left < box.right && box.top < o.bottom && o.top < box.bottom);
		const candidates = [];
		for (let k = 0; k <= Math.round(0.2 / step); k++) {
			candidates.push(0.5 + k * step);
			if (k > 0) {
				candidates.push(0.5 - k * step);
			}
		}
		for (const u of candidates) {
			const place = boxAt(u);
			if (!touches(place.box)) {
				return {...place, free: true};
			}
		}

		return {...boxAt(0.5), free: false};
	}

	/**
	 * The warning mark of a speed mismatch (§12.3, 2.101): a sign of a fixed size (a triangle, drawn in MARK_SIZE × MARK_SIZE), so its width is exact, never estimated: ONE function for the
	 * place of the mark (`placeMark`), the room that a layout makes for it (`makeLabelRoom`), as `labelWidth` is for the label.
	 */
	const MARK_SIZE = 16;
	// 2.103: a mark keeps 12 px from a node box (the box holds the label), 4 px from another mark and from a line that is not its own
	const MARK_NODE_GAP = 12;
	const MARK_GAP = 4;

	function markWidth() {
		return MARK_SIZE;
	}

	/** The room that a mark needs on a line between two node boxes: its width and the distance from the box at each end. */
	function markRoom() {
		return MARK_SIZE + 2 * (MARK_NODE_GAP - MARK_GAP);
	}

	/** The mark of a link: {mismatch, member} when the link has a speed mismatch, or a LAG bundle has a member with one (the first); else null. */
	function markOf(link) {
		if (link.type === 'lag_bundle') {
			const member = (link.members ?? []).find(candidate => candidate.speed_mismatch);

			return member ? {mismatch: member.speed_mismatch, member} : null;
		}

		return link.type === 'physical_link' && link.speed_mismatch ? {mismatch: link.speed_mismatch, member: link} : null;
	}

	/**
	 * The place of the warning mark on its line (§12.3, 2.101): the point between 30 % and 70 % of the line where the box of the mark touches no obstacle (a node box with its label, a label of a
	 * bundle, a mark placed before), the one nearest to the middle; the middle when it is free, and also when no point is free (`free` is false then, and the overlap check lists it).
	 *
	 * @return object  {u, x, y, free, box}; (x, y) is the middle of the mark
	 */
	function placeMark(at, obstacles, step = 0.01, others = [], node_boxes = []) {
		// 2.102: a gap of 4 px round the sign: two marks never touch (8 px between them), and no other line passes through the box of the sign
		// 2.103: a node box (it holds the label) is kept 12 px away: its box is grown by the difference
		const half = markWidth() / 2 + MARK_GAP;
		const grow = MARK_NODE_GAP - MARK_GAP;
		obstacles = [...obstacles, ...node_boxes.map(b => ({left: b.left - grow, right: b.right + grow, top: b.top - grow, bottom: b.bottom + grow}))];
		const boxAt = u => {
			const p = at(u);

			return {u, x: p.x, y: p.y, box: {left: p.x - half, right: p.x + half, top: p.y - half, bottom: p.y + half}};
		};
		// the points of the lines other than the own line (a line as a polyline of 41 points): a box that contains one touches that line
		const points = [];
		others.forEach(other => {
			for (let k = 0; k <= 40; k++) {
				points.push(other(k / 40));
			}
		});
		const touches = box => obstacles.some(o => box.left < o.right && o.left < box.right && box.top < o.bottom && o.top < box.bottom)
			|| points.some(p => p.x > box.left && p.x < box.right && p.y > box.top && p.y < box.bottom);
		for (let k = 0; k <= Math.round(0.2 / step); k++) {
			for (const u of k === 0 ? [0.5] : [0.5 + k * step, 0.5 - k * step]) {
				const place = boxAt(u);
				if (!touches(place.box)) {
					return {...place, free: true};
				}
			}
		}

		return {...boxAt(0.5), free: false};
	}

	/** The curves (u -> point) of the drawn lines other than the line (a, b, index, count): `lines` = [{a, b, index, count}]. */
	function otherCurves(lines, a, b, index, count) {
		return lines.filter(line => !(line.a === a && line.b === b && line.index === index && line.count === count)).map(line => curve(line.a, line.b, line.index, line.count, 16, line.bend).at);
	}

	/**
	 * The places of the labels of the bundles and of the warning marks (2.101) on the node boxes: the labels first, then the marks, each one without touching a node box or a place made before.
	 * `entries` = [{a, b, width, index, count, mark, mark_only}] as `makeLabelRoom` has them. Returns [{box, owners: [a, b], free, mark}] (the boxes of the labels, then of the marks).
	 */
	function placeLabelsAndMarks(entries, node_boxes, lines = []) {
		const placed = [];
		entries.filter(({mark_only}) => !mark_only).forEach(({a, b, width, index, count}) => {
			const place = placeLabel(curve(a, b, index, count).at, width, [...node_boxes, ...placed.map(item => item.box)]);
			placed.push({box: place.box, owners: [a, b], free: place.free, mark: false});
		});
		entries.filter(({mark}) => mark).forEach(({a, b, index, count}) => {
			const place = placeMark(curve(a, b, index, count).at, placed.map(item => item.box), 0.01, otherCurves(lines, a, b, index, count), node_boxes);
			placed.push({box: place.box, owners: [a, b], free: place.free, mark: true});
		});

		return placed;
	}

	/** Groups the links by node pair (either direction): returns link -> {index, count} (the order is the order of the links). */
	function parallelIndex(links) {
		const seen = new Map();
		const total = new Map();
		const keys = links.map(link => [String(link.source.id ?? link.source), String(link.target.id ?? link.target)].sort().join('|'));
		keys.forEach(key => total.set(key, (total.get(key) ?? 0) + 1));
		return links.map((link, i) => {
			const index = seen.get(keys[i]) ?? 0;
			seen.set(keys[i], index + 1);
			return {index, count: total.get(keys[i])};
		});
	}

	// ---- the icon by device class (§12.2 "Device class", 2.71) ----
	// One style: strokes only, drawn in a box of about 16 × 12 around (0, 0); the page scales it to the size of the node (large 1.3, small 0.8: readable in 26 × 18).
	const ICON_DEFS = {
		access_point: [['path', {d: 'M-6.5 -1 A9 9 0 0 1 6.5 -1'}], ['path', {d: 'M-3.6 2 A5 5 0 0 1 3.6 2'}], ['circle', {cx: 0, cy: 5, r: 1.1, fill: 'currentColor'}]],
		phone: [['rect', {x: -4, y: -6, width: 8, height: 12, rx: 1.5}], ['path', {d: 'M-1.8 -3.5 H1.8 M-1.8 3.5 H1.8'}]],
		switch: [['rect', {x: -8, y: -4.5, width: 16, height: 9, rx: 1.5}], ['path', {d: 'M-5 -1.2 H4 L2.2 -3 M5 1.2 H-4 L-2.2 3'}]],
		router: [['circle', {cx: 0, cy: 0, r: 6.2}], ['path', {d: 'M-3.2 0 H3.2 M0 -3.2 V3.2 M-3.2 0 L-2 -1.2 M3.2 0 L2 1.2'}]],
		station: [['rect', {x: -6.5, y: -5.5, width: 13, height: 8.5, rx: 1}], ['path', {d: 'M-3.5 6.5 H3.5 M0 3 V6.5'}]],
		generic: [['rect', {x: -4.5, y: -4.5, width: 9, height: 9, rx: 2}], ['circle', {cx: 0, cy: 0, r: 1.2, fill: 'currentColor'}]],
		proxy: [['rect', {x: -4, y: -4, width: 8, height: 8, rx: 1.5}], ['path', {d: 'M-7 0 H-4 M4 0 H7 M0 -7 V-4 M0 4 V7'}]]
	};
	const CLASS_ORDER = ['access_point', 'phone', 'switch', 'router', 'station', 'generic'];

	/** The icon name of a node: a Proxy its own; a Host the class of its Device (a Host without a Device: generic); a Device its class (none: generic); a group node none. */
	function iconOf(node) {
		if (node.type === 'proxy') {
			return 'proxy';
		}
		const device = node.type === 'host' ? node.device : (node.type === 'device' ? node : null);
		if (node.type !== 'host' && node.type !== 'device') {
			return null;
		}
		return device && CLASS_ORDER.includes(device.device_class) ? device.device_class : 'generic';
	}

	/** The markup of an icon (a constant of this file, no data from the network): for the legend, which is built as text. */
	function iconMarkup(name, stroke, scale = 1) {
		const attrs = a => Object.entries(a).map(([k, v]) => `${k}="${v}"`).join(' ');
		return `<g transform="scale(${scale})" style="fill:none;stroke:${stroke};stroke-width:${1.5 / scale};color:${stroke}">` +
			(ICON_DEFS[name] ?? ICON_DEFS.generic).map(([tag, a]) => `<${tag} ${attrs(a)}/>`).join('') + '</g>';
	}

	/** Counts of the nodes by class name (the classes of CLASS_ORDER). */
	function classCounts(devices) {
		const counts = {};
		devices.forEach(device => {
			const name = CLASS_ORDER.includes(device.device_class) ? device.device_class : 'generic';
			counts[name] = (counts[name] ?? 0) + 1;
		});
		return counts;
	}

	/** "9 access points, 6 stations": the counts by class, the largest first; names = {class: [one, many]}, with %1$s for the number. */
	function classText(counts, names) {
		return CLASS_ORDER.filter(name => counts[name])
			.sort((a, b) => counts[b] - counts[a] || CLASS_ORDER.indexOf(a) - CLASS_ORDER.indexOf(b))
			.map(name => (counts[name] === 1 ? names[name][0] : names[name][1]).replace('%1$s', String(counts[name]))).join(', ');
	}

	/**
	 * Is a node drawn (§12.1, FR-C V-1; 091): a Host or a Device without a drawn link only with the switch "Show devices without links", with "Possible duplicates only", or as the focus
	 * host. A Proxy, a group node and every node with a drawn link: drawn (a Proxy is in the view by the view scope rules).
	 */
	function isDrawn(node, ctx) {
		if (node.type !== 'host' && node.type !== 'device') {
			return true;
		}
		// 2.80 (§9.7, §12.1): a manual Device is drawn also without a link; 2.100: a node that the operator chose in the search too (`is_pinned`)
		return ctx.has_link || ctx.show_unlinked || ctx.only_duplicates || ctx.is_focus || ctx.is_pinned === true || node.manual === true;
	}

	// ---- LAG bundle (§12.3, 2.72; FR-C V-6) ----
	const channelsOf = link => [link.discovered_via === 'manual' ? 'manual' : 'discovered', link.stale || link.superseded_at ? 'faded' : 'solid',
		link.severity !== null && link.severity !== undefined ? 'severity:' + String(link.color ?? link.severity) : 'none'].join('|');

	/**
	 * Port-level links between the same two nodes whose ports on one side, or on both sides, are members of one LAG (the same `lag_id`) are one line when they have the same channels (dash,
	 * colour, opacity); a member with other channels is its own line; a bundle has two or more members, one left is an ordinary line; the members of two LAGs between the same nodes are two
	 * bundles. Device-level links and links that `keep(link)` refuses (a contradicted manual link) are not touched.
	 *
	 * @return array  the lines in the order of the first member: a link as it is, or a bundle {type: 'lag_bundle', source, target, members, label, ...the channels of its members}
	 */
	function bundleLinks(links, keep = () => true) {
		const groups = new Map();
		links.forEach((link, index) => {
			if (link.type !== 'physical_link' || !keep(link) || (!link.source_lag_id && !link.target_lag_id)) {
				return;
			}
			const pair = [String(link.source), String(link.target)];
			// the key: the pair as the link has it, each side with its LAG, and the channels
			const key = [pair.join('>'), link.source_lag_id ?? '-', link.target_lag_id ?? '-', channelsOf(link)].join('#');
			if (!groups.has(key)) {
				groups.set(key, []);
			}
			groups.get(key).push(index);
		});
		const bundled = new Map();      // index of the first member -> bundle
		const skipped = new Set();
		groups.forEach(indexes => {
			if (indexes.length < 2) {
				return;
			}
			const members = indexes.map(i => links[i]);
			const first = members[0];
			const names = [first.source_lag, first.target_lag].filter(name => name !== null && name !== undefined && name !== '');
			// "Trk1 ×2"; both sides known: "lag16 ↔ Trk1 ×2"
			const label = (names.length ? names.join(' ↔ ') + ' ' : '') + '×' + members.length;
			bundled.set(indexes[0], {...first, type: 'lag_bundle', members, count: members.length, label, lag_name: names.join(' ↔ '), edge_id: null});
			indexes.forEach(i => skipped.add(i));
		});
		const out = [];
		links.forEach((link, index) => {
			if (bundled.has(index)) {
				out.push(bundled.get(index));
			}
			else if (!skipped.has(index)) {
				out.push(link);
			}
		});

		return out;
	}

	/**
	 * The tooltip of a LAG bundle (§12.3, 2.73): the first line "LAG <name> ×<N>: <node A> ↔ <node B>", then one line per member: "<port A> ↔ <port B> · <status> · in <x> / out <y> of <speed>" (the
	 * load of side A; the link panel has both sides). Text only (§13): the caller writes it with text(). `words` = {in, out, of, status: {up, down, disabled}, speed: bps -> text}.
	 */
	// The parts of the tooltip of a LAG bundle (task 117 section 7): the title and one {ports, state, load} for each member (the rows of the table of the hint box).
	function bundleHintParts(bundle, words) {
		const name = bundle.lag_name ? bundle.lag_name + ' ' : '';
		const node = side => side?.name ?? side?.label ?? '';
		const members = bundle.members.map(member => {
			const status = side => (side ? (words.status[side] ?? side) : null);
			const a = status(member.source_status);
			const b = status(member.target_status);
			const state = a !== null && b !== null && a !== b ? `${a} / ${b}` : (a ?? b);
			const load = member.source_load;
			const rate = value => (value === null || value === undefined ? '–' : (value === 0 ? '0 bps' : words.speed(value)));
			const has_load = load && (load.in !== null && load.in !== undefined || load.out !== null && load.out !== undefined);
			return {ports: `${member.source_port ?? '?'} ↔ ${member.target_port ?? '?'}`, state,
				load: has_load ? `${words.in} ${rate(load.in)} / ${words.out} ${rate(load.out)}` + (load.speed ? ` ${words.of} ${words.speed(load.speed)}` : '') : null,
				mismatch: member.speed_mismatch && words.mismatch ? words.mismatch(member.speed_mismatch) : null};
		});

		return {title: `LAG ${name}×${bundle.members.length}: ${node(bundle.source)} ↔ ${node(bundle.target)}`, members};
	}

	function bundleTooltip(bundle, words) {
		const parts = bundleHintParts(bundle, words);

		return [parts.title, ...parts.members.map(member => [member.ports, member.state, member.load, member.mismatch].filter(part => part !== null && part !== undefined).join(' · '))].join('\n');
	}

	// ---- the side panel of a node (§12.5 "Structure of a node panel", 2.75, task 094) ----

	/**
	 * The sections of a node panel in their order: Host: Problems, Links, Ports, Identity (folded); Device without association: Identity (with Addresses, open), Links, Ports; Proxy: Links, Ports,
	 * Identity (folded). Links, Ports and Identity are the Device's: a node without a Device has Problems only (a Host) or the header only (a Proxy).
	 *
	 * @return array  [{id, open}]
	 */
	function panelSections(kind, has_device) {
		if (kind === 'host') {
			// task 117 section 6: no Problems section; the problems are the counters of the summary line, and "Problems" of the host menu
			return has_device ? [{id: 'links', open: true}, {id: 'ports', open: true}, {id: 'identity', open: false}] : [];
		}
		if (kind === 'proxy') {
			return has_device ? [{id: 'links', open: true}, {id: 'ports', open: true}, {id: 'identity', open: false}] : [];
		}

		return [{id: 'identity', open: true}, {id: 'links', open: true}, {id: 'ports', open: true}];
	}

	/**
	 * The summary line "<N> links to <M> neighbors · <P> ports (<U> up)" (§12.5, 2.77); a part that is 0 is not shown, and "(<U> up)" goes with the ports. `words`: {link, links, neighbor, neighbors, to,
	 * port, ports, up}, each with %1$s ("to" with %1$s and %2$s).
	 */
	function summaryLine(counts, words) {
		const part = (n, one, many) => (n === 1 ? one : many).replace('%1$s', String(n));
		const parts = [];
		if (counts.links > 0) {
			parts.push(words.to.replace('%1$s', part(counts.links, words.link, words.links)).replace('%2$s', part(counts.neighbors, words.neighbor, words.neighbors)));
		}
		if (counts.ports > 0) {
			parts.push(part(counts.ports, words.port, words.ports) + (counts.up > 0 ? ' (' + words.up.replace('%1$s', String(counts.up)) + ')' : ''));
		}

		return parts.join(' · ');
	}

	/**
	 * The tooltip of a port-level link (§12.3, 2.77): "<A> <port> ↔ <B> <port>"; "<source> · <status A> / <status B>"; one line per side "<node>: in <x> / out <y> of <speed> (<p> %)"; then the
	 * marks, each on its own line. Text only (§13). `link` has source/target (nodes with name), source_port/target_port, source_status/target_status, source_load/target_load, source_text, `marks` (the
	 * caller's texts). `words`: {in, out, of, status: {up, down, disabled}, speed: bps -> text}.
	 */
	// The parts of the tooltip of a link (task 117 section 7): the ports, the status of both ends, the source, the load of each end, the notes (stale, superseded, lost precision).
	function linkHintParts(link, words) {
		// 2.100 (§12.5): the port alias (ifAlias) follows the port name: "Gi0/5 · uplink to core"
		const side = (node, port, alias) => `${node?.name ?? '?'} ${port ?? '?'}${alias ? ` · ${alias}` : ''}`;
		const ports = `${side(link.source, link.source_port, link.source_alias)} ↔ ${side(link.target, link.target_port, link.target_alias)}`;
		const state = side => (side ? (words.status[side] ?? side) : null);
		const statuses = [state(link.source_status), state(link.target_status)].filter(Boolean).join(' / ');
		const rate = value => (value === null || value === undefined ? '–' : (value === 0 ? '0 bps' : words.speed(value)));
		const loads = [];
		[[link.source, link.source_load, link.source_load_reason], [link.target, link.target_load, link.target_load_reason]].forEach(([node, load, reason]) => {
			if (load && ((load.in !== null && load.in !== undefined) || (load.out !== null && load.out !== undefined))) {
				loads.push(`${node?.name ?? '?'}: ${words.in} ${rate(load.in)} / ${words.out} ${rate(load.out)}` + (load.speed ? ` ${words.of} ${words.speed(load.speed)}` : '')
					+ (load.percent !== null && load.percent !== undefined ? ` (${load.percent} %)` : ''));
			}
			else if (reason) {
				// FR-C V-12 item 2 (model 2.93): a side that has no items says so (the link panel says why)
				loads.push(`${node?.name ?? '?'}: ${words.no_data ?? 'no data'}`);
			}
		});

		return {ports, statuses, source: link.source_text ?? '', loads, marks: [...(link.marks ?? [])]};
	}

	function linkTooltip(link, words) {
		const parts = linkHintParts(link, words);
		const lines = [parts.ports, [parts.source, parts.statuses].filter(Boolean).join(' · '), ...parts.loads, ...parts.marks];

		return lines.filter(line => line !== '').join('\n');
	}

	/** The load of a port as "in <x> % / out <y> %" (§4.8): % of the speed, one decimal at most; "—" without items, without speed, or when neither value is known. */
	function loadText(load, words = {in: 'in', out: 'out'}) {
		if (!load || !(load.speed > 0) || ((load.in === null || load.in === undefined) && (load.out === null || load.out === undefined))) {
			return '—';
		}
		const percent = value => (value === null || value === undefined ? '—' : String(Math.round(1000 * value / load.speed) / 10));

		return `${words.in} ${percent(load.in)} % / ${words.out} ${percent(load.out)} %`;
	}

	/**
	 * The near side of the load of the links of a Device (§4.8, 2.88): `neighbors.get` gives only the far side; the near side is on the ports of `ports.get` (a port of a link has `edge_id` and `load`).
	 * Puts it into the link (its source side when the Device is the source of the link, else the target side), so that the tooltip and the panel of a link have both sides as before.
	 */
	function applyNearLoads(links, ports, node_id) {
		const by_edge = new Map();
		ports.forEach(port => {
			if (port.edge_id !== null && port.edge_id !== undefined && Object.prototype.hasOwnProperty.call(port, 'load')) {
				by_edge.set(String(port.edge_id), [port.load ?? null, port.load_reason ?? null]);
			}
		});
		links.forEach(link => {
			if (link.type !== 'physical_link' || link.edge_id === null || link.edge_id === undefined || !by_edge.has(String(link.edge_id))) {
				return;
			}
			const [load, reason] = by_edge.get(String(link.edge_id));
			if (String(link.source) === String(node_id)) {
				link.source_load = load;
				link.source_load_reason = reason;
			}
			else if (String(link.target) === String(node_id)) {
				link.target_load = load;
				link.target_load_reason = reason;
			}
		});
	}

	/**
	 * Line 2 of a Links row (§12.5, 2.84): a part with no value (null, undefined or empty text) is left out together with its separator ("lan0 ↔ 1/1/3 · manual").
	 */
	function joinParts(parts, separator = ' · ') {
		return parts.filter(part => part !== null && part !== undefined && part !== '').join(separator);
	}

	/**
	 * The problems of a Host for the panel: the count by severity (the highest first) and the 5 newest (the smallest age first). `problems` = [{severity_name, severity, color, name, age}].
	 *
	 * @return object  {total, by_severity: [{severity_name, severity, color, count}], newest}
	 */
	function problemSummary(problems) {
		const by = new Map();
		problems.forEach(problem => {
			const key = problem.severity_name ?? String(problem.severity);
			const entry = by.get(key) ?? {severity_name: problem.severity_name, severity: Number(problem.severity ?? 0), color: problem.color ?? null, count: 0};
			entry.count++;
			by.set(key, entry);
		});

		return {
			total: problems.length,
			by_severity: [...by.values()].sort((a, b) => b.severity - a.severity),
			newest: [...problems].sort((a, b) => a.age - b.age).slice(0, 5)
		};
	}

	/**
	 * The rows of the Links section: one row for each link of the Device and one row for each LAG bundle (the same rule as the graph, `bundleLinks`: the same neighbor, the same LAG on the side
	 * where it is known, the same channels). `ports` = the entries of the Connected ports of /ports plus the links that /ports does not give (a superseded link), each
	 * {port_id, edge_id, port, remote_port, remote_device_id, connected_to, status, source, load, stale, last_seen, superseded_at, lag_id, lag, remote_lag_id, remote_lag, device_link_id}.
	 * Order: the natural order of the local port (the first member of a bundle).
	 *
	 * @return array  [{type: 'link', entry} | {type: 'bundle', label, lag_name, members: [entry], count}]
	 */
	function linkRows(entries) {
		const links = entries.map((entry, i) => ({
			type: entry.device_link_id ? 'device_link' : 'physical_link', edge_id: i, source: 'near', target: String(entry.remote_device_id ?? entry.connected_to ?? '?'),
			source_lag_id: entry.lag_id ?? null, source_lag: entry.lag ?? null, target_lag_id: entry.remote_lag_id ?? null, target_lag: entry.remote_lag ?? null,
			discovered_via: entry.source === 'Manual' ? 'manual' : 'lldp', stale: Boolean(entry.stale), superseded_at: entry.superseded_at ?? null, severity: entry.severity ?? null, color: entry.color ?? null, entry
		}));
		const rows = bundleLinks(links).map(line => (line.type === 'lag_bundle'
			? {type: 'bundle', label: line.label, lag_name: line.lag_name, members: line.members.map(member => member.entry), count: line.members.length}
			: {type: 'link', entry: line.entry}));
		const natural = (a, b) => String(a ?? '').localeCompare(String(b ?? ''), undefined, {numeric: true, sensitivity: 'base'});
		const first = row => (row.type === 'bundle' ? row.members[0] : row.entry);

		return rows.sort((a, b) => natural(first(a).port, first(b).port));
	}

	return {applyRunState, compareNodes, applyNearLoads, joinParts, linesThrough, clearThroughLines, lineCrossesNode, labelWidth, linkTooltip, panelSections, summaryLine, linkHintParts, bundleHintParts, loadText, problemSummary, linkRows, makeLabelRoom, bundleTooltip, placeLabel, placeMark, otherCurves, placeLabelsAndMarks, markWidth, markRoom, markOf, MARK_SIZE, MARK_NODE_GAP, clearSector, arcPlace, bundleLinks, runInfoParts, isDrawn, ICON_DEFS, CLASS_ORDER, iconOf, iconMarkup, classCounts, classText, MAX_LABEL_PX, SIZES, BOX_GAP, approxMeasure, runInfoText, cutMiddle, sizeOf, layoutNode, overlappingPairs, resolveOverlaps, distances, placeTree, groupOrder, curve, parallelIndex};
});
