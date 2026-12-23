<?php

/**
 * The graph view of the topology page (topology-1-model.md §12.1). Included by monitoring.topology.view.php, which builds the header (`$html_page`) of both views.
 *
 * @var CView $this
 * @var array $data
 * @var CHtmlPage $html_page
 */

$this->addJsFile('d3.js');
$this->addJsFile('topology.graph.js');
$this->addJsFile('multiselect.js');
$this->includeJsFile('monitoring.topology.view.js.php', ['legend_collapsed' => (int) ($data['legend_collapsed'] ?? 0), 'can_create_host' => (bool) ($data['can_create_host'] ?? false), 'can_lastrun' => (bool) ($data['can_lastrun'] ?? false)]);

// NOTE: CTag/CDiv::addStyle() writes into the element's style="" HTML attribute, which can only hold
// property:value declarations — it cannot hold selector rules. Every class-based rule below was silently
// discarded by the browser when this page used ->addStyle() for a whole stylesheet; a real <style> tag
// (below, via CTag('style', true, ...), same pattern as monitoring.dashboard.print.php) is required instead.
// CTag::addItem() also HTML-escapes a string body, so '>' combinators must be avoided here — #topology-canvas
// (an id selector) is used instead of '.topology-workspace>svg' for exactly that reason.
// topology-1-model.md §12.1 "Width" (2.38): the page keeps the Zabbix minimum width (main, header and footer have min-width 1200 px in
// blue-theme.css); from there the page has no horizontal scroll: the header row wraps, the port table fits the side panel.
$page_styles = '
.topology-prototype{display:flex;flex-direction:column;height:calc(100vh - 150px);min-height:520px}
.topology-prototype.topology-kiosk{height:calc(100vh - 70px)}
.topology-sys-desc{display:inline-block;max-width:calc(100% - 30px);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle}
.topology-workspace{position:relative;display:grid;grid-template-columns:minmax(0,1fr) 400px;grid-template-rows:minmax(0,1fr);flex:1 1 0;min-height:0;overflow:hidden;border:1px solid #d9d9d9;background:#fff}
#topology-canvas{grid-column:1;grid-row:1;width:100%;height:100%;min-width:0;min-height:0;overflow:hidden}
.topology-panel{grid-column:2;grid-row:1;min-width:0;min-height:0;overflow:auto;border-left:1px solid #d9d9d9;padding:16px;position:relative;transition:width .15s ease}
.topology-panel h2{margin-top:0;padding-right:28px}
.topology-wrap{display:block;white-space:normal}
.topology-group .topology-full-rows th,.topology-group .topology-full-rows td{white-space:normal;overflow:visible;text-overflow:clip;overflow-wrap:anywhere}
.topology-more{position:sticky;bottom:-16px;margin:0 -16px -16px;padding:6px 16px;text-align:center;cursor:pointer;background:linear-gradient(rgba(255,255,255,0),#fff 40%)}
.topology-more[hidden]{display:none}
.topology-panel-toggle{position:absolute;top:10px;right:10px;z-index:1}
.topology-workspace.topology-panel-collapsed{grid-template-columns:minmax(0,1fr) 34px}
.topology-workspace.topology-panel-collapsed .topology-panel{padding:10px 4px;overflow:hidden}
.topology-workspace.topology-panel-collapsed .topology-panel h2,
.topology-workspace.topology-panel-collapsed .topology-panel #topology-details{display:none}
.topology-node{cursor:pointer}
.topology-node.device rect{fill:#f3f4f6;stroke:#697386;stroke-width:2;stroke-dasharray:6 4}
.topology-node.host rect{fill:#fff;stroke:#1f2937;stroke-width:2}
.topology-node.proxy rect{fill:#fff;stroke:#1f2937;stroke-width:2}
.topology-graph-state{position:absolute;left:50%;top:40%;transform:translate(-50%,-50%);z-index:2;max-width:560px;padding:12px 20px;text-align:center;font-size:14px;color:#4f5b6b;background:transparent;border-radius:6px}
.topology-graph-state[hidden]{display:none}
.topology-graph-state .topology-state-icon{display:block;font-size:28px;line-height:32px;color:#9aa3af;margin-bottom:6px}
.topology-graph-state .topology-state-icon::before{font-size:28px}
.topology-graph-state .topology-state-title{display:block;font-size:14px;color:#4f5b6b}
.topology-graph-state .topology-state-text{display:block;font-size:12px;color:#7b8794;margin-top:2px}
.topology-graph-state.topology-state-warning{border:1px solid #f0ad4e;background:#fffaf0;color:#3a3a3a}
.topology-graph-state.topology-state-warning .topology-state-icon{display:none}
.topology-graph-skeleton{position:absolute;left:50%;top:40%;transform:translate(-50%,-50%);z-index:2;width:260px;height:120px;pointer-events:none}
.topology-graph-skeleton[hidden]{display:none}
.topology-graph-skeleton i{position:absolute;width:34px;height:34px;border-radius:50%;background:#e3e7ec;animation:topology-skeleton 1.2s ease-in-out infinite}
.topology-graph-skeleton i:nth-child(1){left:20px;top:6px}
.topology-graph-skeleton i:nth-child(2){left:113px;top:0}
.topology-graph-skeleton i:nth-child(3){left:206px;top:6px;animation-delay:.2s}
.topology-graph-skeleton i:nth-child(4){left:66px;top:76px;animation-delay:.4s}
.topology-graph-skeleton i:nth-child(5){left:160px;top:76px;animation-delay:.6s}
@keyframes topology-skeleton{0%,100%{opacity:.45}50%{opacity:1}}
@media (prefers-reduced-motion: reduce){
	.topology-graph-skeleton i{animation:none;opacity:.8}
	#topology-canvas *{transition:none !important;animation:none !important}
}
.topology-find{position:absolute;left:8px;top:8px;z-index:4;width:300px}
.topology-find-input{width:100%}
.topology-find-results{margin-top:2px;max-height:60vh;overflow:auto;font-size:12px;background:#fff;border:1px solid #d9d9d9;border-radius:4px;box-shadow:0 1px 3px rgba(0,0,0,.2)}
.topology-find-row{display:flex;align-items:center;gap:8px;padding:4px 8px;cursor:pointer}
.topology-find-row svg{flex:0 0 22px}
.topology-find-row .topology-find-name{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.topology-find-row .topology-find-matched{flex:0 1 auto;max-width:45%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.topology-find-row.topology-find-active,.topology-find-row:hover{background:#e8f1fb}
.topology-find-header{padding:6px 8px 2px;font-size:11px;font-weight:600;color:#7b8794;text-transform:none}
.topology-find-kind{flex:0 0 auto;padding:0 6px;border-radius:8px;background:#eef1f4;color:#4f5b6b;font-size:11px}
.topology-find-note{padding:5px 8px}
.topology-legend{position:absolute;left:8px;bottom:8px;z-index:3;display:flex;flex-direction:column-reverse;max-width:calc(100% - 16px);max-height:calc(100% - 54px);font-size:12px;background:#fff;border:1px solid #d9d9d9;border-radius:4px;box-shadow:0 1px 3px rgba(0,0,0,.12)}
.topology-legend-head{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:5px 8px;cursor:pointer;user-select:none}
.topology-legend-body{padding:2px 8px 8px;column-count:2;column-gap:20px;width:560px;max-width:100%;box-sizing:border-box;overflow-y:auto;min-height:0}
/* an empty or "too many nodes" state: its text is at the top of the area (under Find), the legend takes three columns and stays below the text */
.topology-workspace:has(.topology-graph-state:not([hidden])) .topology-graph-state{top:64px;transform:translate(-50%,0)}
.topology-workspace:has(.topology-graph-state:not([hidden])) .topology-legend{max-height:calc(100% - 64px - 150px)}
.topology-workspace:has(.topology-graph-state:not([hidden])) .topology-legend-body{column-count:3;width:min(810px,100%)}
.topology-legend-section{break-inside:avoid}
.topology-legend.topology-legend-collapsed .topology-legend-body{display:none}
.topology-map-controls{position:absolute;left:316px;top:8px;z-index:3;display:flex;flex-direction:row;align-items:center;gap:4px}
.topology-zoom-value{min-width:44px;text-align:center;font-size:12px;color:#4f5b6b}
.topology-map-controls{height:34px;padding:0 6px;box-sizing:border-box;background:#fff;border:1px solid #d9d9d9;border-radius:4px}
.topology-map-controls .btn-icon{color:#4f5b6b}
.topology-legend h4{margin:6px 0 2px;text-transform:uppercase}
.topology-legend-row{display:flex;align-items:center;gap:8px;margin:1px 0}
.topology-legend-row svg{flex:0 0 44px}
.topology-label{font-size:12px;pointer-events:none}
.topology-label-link{cursor:pointer}
.topology-label-link:hover{text-decoration:underline}
.topology-link{stroke:#77818d;stroke-width:2}
.topology-group{margin:14px 0}
.topology-group h3{margin:0 0 6px}
.topology-address-list{list-style:none;margin:0;padding:0}
.topology-address{padding:6px 0;border-bottom:1px solid #e5e7eb}
.topology-address-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.topology-address-value{overflow:hidden;text-overflow:ellipsis;word-break:break-all}
.topology-address-value.topology-class-value{word-break:normal;overflow-wrap:normal}
.topology-nowrap{white-space:nowrap}
.topology-address-count{cursor:pointer}
.topology-address-source{margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.topology-address-identity{width:100%;table-layout:auto;border-collapse:collapse;margin-bottom:6px}
.topology-address-identity th{text-align:left;padding:3px 6px 3px 0;white-space:nowrap;width:1%}
.topology-group .topology-address-identity{table-layout:auto}
.topology-group .topology-address-identity th{overflow:visible;text-overflow:clip}
.topology-address-identity td{padding:3px 4px 3px 0;vertical-align:middle}
.topology-copy-button{padding:1px 7px;white-space:nowrap;margin-left:auto}
.topology-group-help{margin:0 0 6px}
.topology-group table{width:100%;table-layout:fixed;border-collapse:collapse}
.topology-col-port{width:22%}
.topology-col-status{width:18%}
.topology-col-source{width:58px}
.topology-col-action{width:58px}
.topology-group th,.topology-group td{padding:6px 6px;border-bottom:1px solid #e5e7eb;text-align:left;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle}
.topology-group td.topology-mac-list{white-space:normal;word-break:break-all}
.topology-status-dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:5px;vertical-align:middle}
.topology-status-up{background:#2ecc71}
.topology-status-down{background:#e74c3c}
.topology-status-disabled{background:#94a3b8}
.topology-source-badge{display:inline-block;padding:1px 6px;border-radius:3px;background:#eef0f3;white-space:nowrap}
.topology-source-lldp{background:#e3edf7}
.topology-source-manual{background:#fdf1de}
.topology-promote{margin-top:14px}
.topology-promote-search{width:100%;box-sizing:border-box;margin-bottom:4px}
.topology-promote-results{max-height:140px;overflow-y:auto;border:1px solid #d9d9d9;border-radius:3px;margin-bottom:6px}
.topology-promote-results:empty{display:none;border:none}
.topology-promote-result{padding:5px 8px;cursor:pointer}
.topology-promote-result:hover,.topology-promote-result.selected{background:#eef6fc}
.topology-promote-result-proxy::before{content:"P "}
.topology-promote-selected{margin-bottom:6px}
.topology-severity-badge{display:inline-block;padding:2px 8px;border-radius:3px}
.topology-empty{padding:8px 0}
.topology-port-reports{display:block;white-space:normal;overflow:visible;text-overflow:clip}
.topology-device-reports{margin-bottom:6px}
.topology-link-pick{background:#eef6fc;border:1px solid #bcd9ee;border-radius:4px;padding:6px 10px}
.topology-link-pick:empty{display:none}
.topology-link-pick a{margin-left:8px;cursor:pointer}
.topology-link-button,.topology-unlink-button{padding:2px 7px;white-space:nowrap}
.topology-crawl-state{flex:0 0 auto;margin-bottom:12px;border:1px solid #d9d9d9;background:#fbfbfb;font-size:12px}
.topology-crawl-state[hidden]{display:none}
.topology-crawl-head{display:flex;align-items:center;gap:8px;padding:6px 10px;cursor:pointer;font-weight:bold}
.topology-crawl-rule{padding:6px 10px;border-top:1px solid #e6e6e6}
.topology-crawl-rule .topology-crawl-line{display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:3px}
.topology-crawl-badge{display:inline-block;padding:0 6px;border-radius:2px;background:#e6e6e6;color:#1f2933}
.topology-crawl-badge[data-state=running]{background:#d6f0d6}
.topology-crawl-reasons a{margin-right:12px;white-space:nowrap}
.topology-crawl-state.topology-crawl-collapsed .topology-crawl-rule{display:none}
.topology-filter-bar{display:flex;align-items:center;gap:8px 12px;flex-wrap:nowrap;flex:0 0 auto;margin-bottom:12px;padding:6px 10px;border:1px solid #d9d9d9;background:#fbfbfb}
.topology-filter-field{display:flex;align-items:center;gap:6px;flex-wrap:nowrap;white-space:nowrap}
.topology-filter-bar label{font-size:12px;color:#1f2933;margin-right:4px}
.topology-node.topology-hover .topology-shape{stroke:#0b6fb8!important;stroke-width:4!important}
.topology-node.topology-selected .topology-shape{stroke:#0275b8!important;stroke-width:4!important}
.topology-link-glow{fill:none;stroke:transparent;pointer-events:none}
.topology-link-glow.topology-link-hover{stroke:#2b7dbc;stroke-opacity:.45}
.topology-link-glow.topology-link-selected{stroke:#0275b8;stroke-opacity:.8}
.topology-not-in-view{margin:0 0 6px}
.topology-node-head{margin-bottom:10px}
.topology-node-icon{flex:0 0 24px}
.topology-problem-row{display:flex;align-items:baseline;gap:8px;padding:3px 0;border-bottom:1px solid #eef1f4}
.topology-severity-badge{flex:0 0 auto;padding:0 6px;border-radius:2px;font-size:11px;line-height:16px;color:#fff}
.topology-severity-2,.topology-severity-1,.topology-severity-0{color:#1f2c33}
.topology-problem-name{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.topology-problem-age{flex:0 0 auto;font-size:11px}
.topology-confirm-text{white-space:normal;line-height:1.4}
.topology-device-form{padding:0 0 8px}.topology-device-form .form-grid{display:block}.topology-device-form .form-grid>label{display:block;margin:8px 0 2px}.topology-device-form input[type=text],.topology-device-form select{width:100%;box-sizing:border-box}
.topology-device-form .topology-port-table{width:100%}.topology-field-help{font-size:12px;line-height:1.4;margin-top:2px}
.topology-form-buttons{display:flex;gap:6px;margin-top:10px}
.topology-decision-card{border:1px solid #dfe4e7;border-radius:3px;padding:8px;margin:6px 0}
.topology-decision-text{white-space:normal;line-height:1.4;margin-bottom:6px}
.topology-decision-buttons{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}
.topology-consequence{white-space:normal;line-height:1.4;font-size:12px;margin-top:4px}
.topology-contradicted-tag{display:inline-block;background:#fff4e5;border:1px solid #b45309;color:#7a3a05;border-radius:3px;padding:0 5px;font-size:11px;margin-left:6px}
.topology-pair-table th,.topology-pair-table td{text-align:left;vertical-align:top;word-break:break-all;padding:2px 6px 2px 0}
.topology-pair-table thead th{font-weight:bold}
.topology-node-name{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding-right:30px}
.topology-node-icon{flex:0 0 auto}
.topology-host-name,.topology-node-title{word-break:break-all}
.topology-node-kind{background:#eef2f5;border:1px solid #d6dde2;border-radius:3px;padding:1px 6px}
.topology-node-badges{margin-top:4px;display:flex;flex-wrap:wrap;gap:4px}
.topology-text-badge{background:#fff4e5;border:1px solid #f0c78a;border-radius:3px;padding:1px 6px}
.topology-node-actions{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:8px}
.topology-node-summary{margin-top:6px}
.topology-menu{position:relative;display:inline-block}
.topology-menu-button{padding:0 5px;cursor:pointer;background:#fff;border:1px solid #d9d9d9;border-radius:3px}
.topology-menu-list{position:fixed;z-index:1001;margin:0;padding:4px 0;list-style:none;min-width:140px;background:#fff;border:1px solid #b9c4cc;border-radius:3px;box-shadow:0 3px 10px rgba(0,0,0,.2)}
.topology-menu-list[hidden]{display:none}
.topology-menu-item{display:block;width:100%;box-sizing:border-box;text-align:left;padding:5px 12px;background:none;border:0;cursor:pointer;text-decoration:none;white-space:nowrap}
.topology-menu-item:hover{background:#eef6fc}
.topology-section{margin:10px 0;border-top:1px solid #e1e6ea;padding-top:6px}
.topology-section>summary{cursor:pointer;padding:2px 0}
.topology-port-group>summary{cursor:pointer;margin:6px 0 2px}
.topology-links-table{width:100%;border-collapse:collapse;table-layout:fixed}
.topology-links-table td.topology-link-main{padding:4px 3px;border-bottom:1px solid #eef1f3;overflow:visible}
.topology-links-table tr[hidden]{display:none}
.topology-link-line1{display:flex;align-items:center;justify-content:space-between;gap:6px;white-space:nowrap}
.topology-link-name{min-width:0;overflow:hidden}
.topology-link-line2{margin-top:1px}
.topology-link-row.topology-row-hover td{background:#e3f0fa}
.topology-neighbor{cursor:pointer}
span.topology-neighbor{cursor:default}
.topology-bundle-toggle{padding:0 3px 0 0}
.topology-link-member td.topology-link-main{padding-left:18px}
.topology-problem-counts{margin:4px 0}
.topology-problems-table{width:100%;border-collapse:collapse}
.topology-problems-table td{padding:2px 3px;border-bottom:1px solid #eef1f3;white-space:nowrap}
.topology-problems-all{margin-top:4px}
.topology-identity>summary~table{margin-top:4px}
.topology-group-fold{margin:8px 0}
.topology-back{margin:0 0 6px}
.topology-back-button{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.topology-dialog-error{display:block;margin:0 0 8px;padding:6px 8px;color:#fff;background:#e45959;border-radius:2px}
.topology-dialog-error[hidden]{display:none}
.topology-port-table th{text-align:left;padding:0 4px 2px 0}
.topology-port-table td{padding:0 4px 4px 0}
.topology-port-table input{width:150px}
.topology-group-row{cursor:pointer}
.topology-group-row:hover{background:#eef6fc}
';

// The filter (UI spec 0.7 §12.10 item 2, D96 item 3; model §12.1 "Filter in the profile"): the filter of the other Monitoring pages (CFilter), collapsible from the button "Filter" at the right of the switch,
// in two columns: Host groups, Focus host, Depth | Possible duplicates only, Show devices without links. Apply and Reset are the page's own buttons (the same ids, the profile keys web.topology.filter.*
// and the URL filter do not change); the form is not submitted. Open or closed is kept in web.topology.filter.active, as the other filters do.
$topology_filter = (new CFilter())
	->setProfile('web.topology.filter')
	->setActiveTab((int) CProfile::get('web.topology.filter.active', 1))
	->hideFilterButtons()
	->addFilterTab(_('Filter'), [
		(new CFormGrid())
			->addItem([
				new CLabel(_('Host groups'), 'groupids_ms'),
				new CFormField((new CMultiSelect([
					'name'        => 'groupids[]',
					'object_name' => 'hostGroup',
					'data'        => $data['filter_groups'],
					'popup' => [
						'parameters' => [
							'srctbl'  => 'host_groups',
							'srcfld1' => 'groupid',
							'dstfrm'  => CFilter::FORM_NAME,
							'dstfld1' => 'groupids_'
						]
					]
				]))->setWidth(ZBX_TEXTAREA_FILTER_STANDARD_WIDTH))
			])
			->addItem([
				new CLabel(_('Focus host'), 'hostid_ms'),
				new CFormField((new CMultiSelect([
					'name'        => 'hostid',
					'object_name' => 'hosts',
					'multiple'    => false,
					'data'        => $data['filter_host'],
					'popup' => [
						'parameters' => [
							'srctbl'  => 'hosts',
							'srcfld1' => 'hostid',
							'dstfrm'  => CFilter::FORM_NAME,
							'dstfld1' => 'hostid'
						]
					]
				]))->setWidth(ZBX_TEXTAREA_FILTER_STANDARD_WIDTH))
			])
			->addItem([
				new CLabel(_('Depth'), 'topology-filter-hops'),
				new CFormField([
					(new CSelect('hops'))
						->setId('topology-filter-hops')
						->setValue($data['filter_hops'])
						->addOptions(CSelect::createOptionsFromArray([
							'' => _('No limit'), 1 => '1', 2 => '2', 3 => '3', 4 => '4', 5 => '5', 6 => '6'
						])),
					// the help text of the view scope is in a hint, not as fixed text above the graph (§12.1)
					makeHelpIcon(_('The Hosts of the selected host groups and the focus host are the start nodes. The view shows every '.
						'node at a distance of Depth or less from a start node (no Depth: no limit). Distance counts only links: one '.
						'physical link or device-level link is 1; a Device and its Host or Proxy, and a Host and its monitoring Proxy, '.
						'are never a hop. Only links whose two ends are in the view are drawn. Each node is drawn as its Host or Proxy, '.
						'also at the edge of the view. "Reset" clears the selection and the filter: the graph is empty again, as at the first visit.'))
				])
			]),
		(new CFormGrid())
			// §12.1 (2.47, FR-C V-16): only the Devices that have a duplicate candidate; V-1: the Devices without a link are drawn too (small); both are part of the filter
			->addItem([
				new CLabel(_('Possible duplicates only'), 'topology-filter-duplicates'),
				new CFormField((new CCheckBox('only_duplicates'))->setId('topology-filter-duplicates')->setChecked($data['filter_duplicates']))
			])
			->addItem([
				new CLabel(_('Show devices without links'), 'topology-filter-unlinked'),
				new CFormField((new CCheckBox('show_unlinked'))->setId('topology-filter-unlinked')->setChecked($data['filter_unlinked']))
			])
	], (new CDiv([
		(new CButton('topology-filter-apply', _('Apply'))),
		(new CButton('topology-filter-clear', _('Reset')))->addClass(ZBX_STYLE_BTN_ALT)
	]))->addClass(ZBX_STYLE_FILTER_FORMS));

// the switch Graph | Last run | Snapshots and the button "Filter" are one row: the filter's own row of buttons is at the right, the switch is put over its left end
$topology_filter = (new CDiv([$switch_row, $topology_filter]))->setId('topology-filter-wrap');
$html_page->addItem(new CTag('style', true, '
	#topology-filter-wrap {position: relative; flex: 0 0 auto}
	#topology-filter-wrap #topology-switch-row {position: absolute; left: 0; top: 0; z-index: 20; margin: 0}
	#topology-filter-wrap .filter-space {margin-bottom: 8px}
'));

$html_page
	->addItem(
		(new CDiv([
			// §12.1 "Page header" (2.98): the title, the run state, the switch and the buttons are the header of the page (monitoring.topology.view.php); here only the message of a link in progress
			(new CDiv())->setId('topology-link-pick')->addClass('topology-link-pick'),
			$topology_filter,
			// UI §12.12: the state of the topology discovery rules (collapsible); the script fills it and shows it while a rule exists
			(new CDiv())->setId('topology-crawl-state')->addClass('topology-crawl-state')->setAttribute('hidden', 'hidden'),
			(new CDiv([
				// the controls of the graph, in the corner of the graph area (like the zoom controls of the Geomap widget): zoom in, zoom out, Fit (task 117 section 2)
				(new CDiv([
					(new CSimpleButton())->setId('topology-zoom-out')->addClass(ZBX_STYLE_BTN_ICON)->addClass('zi-minimize')->setHint(_('Zoom out'), '', false)->setAttribute('aria-label', _('Zoom out')),
					(new CSpan('100%'))->setId('topology-zoom-value')->addClass('topology-zoom-value')->setAttribute('aria-live', 'off'),
					(new CSimpleButton())->setId('topology-zoom-in')->addClass(ZBX_STYLE_BTN_ICON)->addClass(ZBX_ICON_PLUS)->setHint(_('Zoom in'), '', false)->setAttribute('aria-label', _('Zoom in')),
					(new CSimpleButton())->setId('topology-fit')->addClass(ZBX_STYLE_BTN_ICON)->addClass(ZBX_ICON_EXPAND)->setHint(_('Fit'), '', false)->setAttribute('aria-label', _('Fit'))
				]))->setId('topology-map-controls')->addClass('topology-map-controls'),
				// Find a device (model 2.100 §12.1, FR-C V-24): an overlay at the top left of the graph area, next to the controls (not a row of the filter)
				(new CDiv([
					(new CTextBox('topology-find', '', false))->setId('topology-find-input')->addClass('topology-find-input')->setAttribute('placeholder', _('Find a device'))
						->setAttribute('autocomplete', 'off')->setAttribute('aria-label', _('Find a device'))->setAttribute('title', _('Name, MAC address or IP address')),
					(new CDiv())->setId('topology-find-results')->addClass('topology-find-results')->setAttribute('hidden', 'hidden')->setAttribute('role', 'listbox')
				]))->setId('topology-find')->addClass('topology-find'),
				(new CTag('svg', true))->setId('topology-canvas'),
				// 2.117 (model §12.1 "View scope"): the empty start asks for a filter; 2.136 and 2.137 say why nothing is drawn (the page sets the text from `view_state` of the answer)
				(new CDiv(array_fill(0, 5, new CTag('i', true))))->setId('topology-graph-skeleton')->addClass('topology-graph-skeleton')->setAttribute('hidden', 'hidden')->setAttribute('aria-hidden', 'true'),
				(new CDiv())->setId('topology-graph-state')->addClass('topology-graph-state')->setAttribute('hidden', 'hidden')->setAttribute('role', 'status'),
				(new CDiv([
					(new CButton('topology-panel-toggle', '»'))
						->addClass(ZBX_STYLE_BTN_ALT)
						->addClass('topology-panel-toggle')
						->setHint(_('Collapse'), '', false),
					(new CTag('h2', true, _('Device details')))->setId('topology-details-title'),
					(new CDiv(_('Select a device to inspect its ports, a host to see its active problems, or a link to see its details.')))->setId('topology-details'),
					(new CDiv('▾ '._('more below')))->setId('topology-more-hint')->addClass('topology-more')->setAttribute('hidden', 'hidden')
				]))
					->setId('topology-panel')
					->addClass('topology-panel')
			]))->addClass('topology-workspace')
		]))->addClass('topology-prototype'.($data['web_layout_mode'] == ZBX_LAYOUT_KIOSKMODE ? ' topology-kiosk' : ''))
	);

// shown by monitoring.topology.view.php after the page, as before
$page_after = [
	new CTag('style', true, $page_styles),
	(new CScriptTag('view.init();'))->setOnDocumentReady()
];
