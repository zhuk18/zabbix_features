<?php

/**
 * The topology page (topology-1-model.md 2.98, §12.1 "Page header"): one header for the three views: the graph, the last run and the snapshots (2.140). The body of each view is in its own file
 * (monitoring.topology.graph.php, monitoring.topology.lastrun.body.php), included below.
 *
 * @var CView $this
 * @var array $data
 */

$this->addJsFile('layout.mode.js');      // the kiosk mode button of the header
$this->enableLayoutModes();
$web_layout_mode = $this->getLayoutMode();
$data['web_layout_mode'] = $web_layout_mode;

$is_graph = $data['view'] === CControllerTopologyView::VIEW_GRAPH;

$view_url = static fn (string $view): string => (new CUrl('zabbix.php'))
	->setArgument('action', 'topology.view')
	->setArgument('view', $view)
	->getUrl();

// 1. the run state, grey text (§12.1 "Page header", §12.7 "Behind the data"): "<N> reporters have new data since the last run · Last run: <time>", "Reconciliation in progress",
// "Run requested". The page's script keeps the text up to date (the status action is polled); this is the text at the load of the page.
$run_parts = [];
$run_kind = '';
if ($data['running']) {
	$run_kind = 'progress';
	$run_parts[] = _('Reconciliation in progress');
}
elseif ($data['requested_by_user']) {      // 2.146 (FR-C V-21): only a user's request; a timer or data request shows only as "<N> reporters have new data"
	$run_parts[] = _('Run requested');
	$run_kind = 'requested';
}
if ($data['reporters_new_data'] > 0) {
	$run_kind = $run_kind !== '' ? $run_kind : 'new-data';
	$run_parts[] = _n('%1$s reporter has new data since the last run', '%1$s reporters have new data since the last run',
		$data['reporters_new_data']
	);
	$run_parts[count($run_parts) - 1] = str_replace('%1$s', (string) $data['reporters_new_data'], $run_parts[count($run_parts) - 1]);
}
$run_line = [implode(' · ', $run_parts)];
if (($data['status']['finished_at'] ?? null) !== null) {
	$run_time = zbx_date2str(DATE_TIME_FORMAT_SECONDS, (int) $data['status']['finished_at']);
	[$before, $after] = explode('%1$s', _('Last run: %1$s')) + [1 => ''];
	// the time of the last run opens the window "Last run" (D197); for a user who may not open it, it is text
	$run_line = array_merge($run_line, [$run_parts ? ' · ' : '', $before, $data['can_lastrun']
		? (new CLinkAction($run_time))->setId('topology-run-time')
		: $run_time, $after]);
	$run_kind = $run_kind !== '' ? $run_kind : 'idle';
}
$run_busy = $data['running'] || ($data['requested'] ?? false) || $data['requested_by_user'];

// the switch of the views (the same control as View | Edit of Monitoring → Services): 2.140 (FR-C V-26, A-6): the third item, Snapshots, is for the Super admin only; the user does not see it otherwise
$view_names = [CControllerTopologyView::VIEW_GRAPH => _('Graph'), CControllerTopologyView::VIEW_LASTRUN => _('Last run'), CControllerTopologyView::VIEW_SNAPSHOTS => _('Snapshots')];
$view_switch = (new CRadioButtonList('view', $data['view']))->setId('topology-view-switch');
foreach (CControllerTopologyView::viewsFor((int) CWebUser::getType()) as $view_value) {
	$view_switch->addValue($view_names[$view_value], $view_value);
}
$view_switch->disableAutocomplete()->setModern(true);

$html_page = (new CHtmlPage())
	->setTitle(_('Topology'))
	->setWebLayoutMode($web_layout_mode)
	->setControls(
		(new CTag('nav', true,
			(new CList())
				->addItem(
					(new CSpan([
						(new CSpan())->addClass('topology-run-dot'),
						(new CSpan($run_line))->setId('topology-run-text')
					]))
						->setId('topology-run-line')
						->setAttribute('data-state', $run_kind)
						->addClass(ZBX_STYLE_GREY)
				)
				->addItem($is_graph && $data['can_discover'] ? (new CSimpleButton(_('Discover network')))->setId('topology-discover') : null)
				->addItem($data['runs_stopped'] && !$data['can_run_stopped']
					? null
					: (new CSimpleButton(_('Run reconciliation')))
						->setId('topology-ingest-run')
						->setAttribute('data-runs-stopped', $data['runs_stopped'] ? '1' : '0')
						->setEnabled(!$run_busy)
				)
				->addItem($is_graph ? (new CSimpleButton(_('Create device')))->setId('topology-create-device') : null)
				->addItem(get_icon('kioskmode', ['mode' => $web_layout_mode]))
		))->setAttribute('aria-label', _('Content controls'))
	);

// 3. "The reconciliation does not run": a warning under the header, in both views (§12.7); the script shows and hides it with the state of the run
$executor_box = makeMessageBox(ZBX_STYLE_MSG_WARNING, [], _('The reconciliation does not run. Check that StartTopologyManagers=1 is set in the configuration file of Zabbix server and that the server runs.'), false)
	->setId('topology-executor-missing');
if (!$data['executor_missing']) {
	$executor_box->setAttribute('hidden', 'hidden');
}
// a message box is displayed by its class: the attribute `hidden` alone does not hide it
$html_page->addItem(new CTag('style', true, '#topology-executor-missing[hidden]{display:none}'));
$html_page->addItem($executor_box);
// FR-C V-21 (2.137): no run has ended yet and a topology rule has a snapshot; the script hides it when the status says a run has ended
$never_box = makeMessageBox(ZBX_STYLE_MSG_WARNING, [], _('The reconciliation has never run. Check that StartTopologyManagers=1 is set in the configuration file of Zabbix server, or click Run reconciliation.'), false)
	->setId('topology-never-ran');
if (!$data['never_ran']) {
	$never_box->setAttribute('hidden', 'hidden');
}
$html_page->addItem(new CTag('style', true, '#topology-never-ran[hidden]{display:none}'));
$html_page->addItem($never_box);
// D111 item 4: the automatic runs are stopped after a crash; a user who can't request the next run sees who does
if ($data['runs_stopped'] && !$data['can_run_stopped']) {
	$html_page->addItem(makeMessageBox(ZBX_STYLE_MSG_WARNING, [],
		_('Topology runs are stopped after a crash. Only a Super admin can request the next run.'), false
	)->setId('topology-runs-stopped'));
}

// the switch Graph | Last run | Snapshots under the header and the warnings (task 188, sheet 11); the filter button of the graph view is at the right of this row (part 2)
// the graph view has the Filter button at the right of this row: it puts the row inside its filter (monitoring.topology.graph.php)
$switch_row = (new CDiv($view_switch))->setId('topology-switch-row');
if (!$is_graph) {
	$html_page->addItem($switch_row);
}
$html_page->addItem(new CTag('style', true, '
	#topology-switch-row {display: flex; align-items: center; justify-content: space-between; margin: 0 0 8px}
	#topology-run-line {display: inline-flex; align-items: center; gap: 6px}
	#topology-run-line .topology-run-dot {display: none; width: 8px; height: 8px; border-radius: 50%; flex: none; background: #768d99}
	#topology-run-line[data-state] .topology-run-dot {display: inline-block}
	#topology-run-line[data-state=""] .topology-run-dot {display: none}
	#topology-run-line[data-state="new-data"] .topology-run-dot, #topology-run-line[data-state="requested"] .topology-run-dot {background: #0275b8}
	#topology-run-line[data-state="finished"] .topology-run-dot {background: #59db8f}
	#topology-run-line[data-state="progress"] .topology-run-dot {width: 10px; height: 10px; background: none; border: 2px solid #b0bec5; border-top-color: #0275b8; animation: topology-run-spin 0.9s linear infinite}
	@keyframes topology-run-spin {to {transform: rotate(360deg)}}
	@media (prefers-reduced-motion: reduce) {#topology-run-line[data-state="progress"] .topology-run-dot {animation: none}}
'));

// the switch (the same control as View | Edit of Monitoring → Services): a click on the value that is not selected opens the URL of that view
$view_urls = [
	CControllerTopologyView::VIEW_GRAPH => $view_url(CControllerTopologyView::VIEW_GRAPH),
	CControllerTopologyView::VIEW_LASTRUN => $view_url(CControllerTopologyView::VIEW_LASTRUN),
	CControllerTopologyView::VIEW_SNAPSHOTS => $view_url(CControllerTopologyView::VIEW_SNAPSHOTS)
];
$switch_script = '
	document.querySelectorAll("input[type=radio][name=view]").forEach(input => {
		if (!input.checked) {
			input.addEventListener("click", () => { location.href = '.json_encode($view_urls).'[input.value]; });
		}
	});';

$page_after = [];
if ($is_graph) {
	include __DIR__.'/monitoring.topology.graph.php';
}
else {
	$this->addJsFile('topology.graph.js');
	$this->includeJsFile('monitoring.topology.header.js.php');
	if ($data['view'] === CControllerTopologyView::VIEW_SNAPSHOTS) {
		$this->includeJsFile('monitoring.topology.snapshots.js.php');      // the popup "Rows" (task 186)
	}
	include __DIR__.'/'.($data['view'] === CControllerTopologyView::VIEW_SNAPSHOTS ? 'monitoring.topology.snapshots.body.php' : 'monitoring.topology.lastrun.body.php');
}

$html_page->show();

foreach ($page_after as $item) {
	$item->show();
}

(new CScriptTag($switch_script))->setOnDocumentReady()->show();
