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
 * The window "Last run" (UI spec §12.7, D197). Every string that a neighbor announced is data: it goes through the tag classes, which escape it (§13).
 *
 * @var CView $this
 * @var array $data
 */

$summary = $data['summary'];
$status = $data['status'];
$result = $data['result'];

$time = static fn (?int $clock): string => $clock ? zbx_date2str(DATE_TIME_FORMAT_SECONDS, $clock) : '–';

// the list Neighbors with the filter that a number of the window stands for; `filter_set=1` sets the filter of the list, so what is not named is not restricted
$list_url = static function (array $filter = []): CUrl {
	$url = (new CUrl('zabbix.php'))->setArgument('action', 'topologyneighbor.list')->setArgument('filter_set', 1);

	foreach ($filter as $name => $value) {
		$url->setArgument($name, $value);
	}

	return $url;
};

$result_labels = [
	CTopologyRunSummary::RESULT_IDLE => [_('No run yet'), ZBX_STYLE_GREY],
	CTopologyRunSummary::RESULT_RUNNING => [_('Running'), ZBX_STYLE_ORANGE],
	CTopologyRunSummary::RESULT_DONE => [_('Done'), ZBX_STYLE_GREEN],
	CTopologyRunSummary::RESULT_DONE_WITH_WARNINGS => [_('Done with warnings'), ZBX_STYLE_ORANGE],
	CTopologyRunSummary::RESULT_FAILED => [_('Failed'), ZBX_STYLE_RED]
];

// ---- the run summary ----
$summary_table = (new CTableInfo())->setId('topology-lastrun-summary');
$summary_table->addRow([_('Status'), (new CSpan($result_labels[$result][0]))->addClass($result_labels[$result][1])->setId('topology-lastrun-result')]);
if (($status['error'] ?? '') !== '') {
	$summary_table->addRow([_('Error'), (string) $status['error']]);
}
$summary_table->addRow([_('Started'), $time($status['started_at'] ?? null)]);
$summary_table->addRow([_('Finished'), $time($status['finished_at'] ?? null)]);
$summary_table->addRow([_('Started by'), (string) ($status['started_by'] ?? '–').(($status['started_reason'] ?? null) !== null ? ' ('.$status['started_reason'].')' : '')]);      // 2.146: started_reason, the reason of the request that this run took

if ($summary !== null) {
	$summary_table->addRow([_('Changes'), implode(', ', [
		_s('Devices created: %1$s', $summary['devices_created'] ?? 0),
		_s('links created: %1$s', $summary['links_created'] ?? 0),
		_s('links superseded: %1$s', $summary['links_superseded'] ?? 0),
		_s('links revived: %1$s', $summary['links_revived'] ?? 0)
	])]);

	$duplicates = $summary['duplicate_candidates'] ?? [];
	$summary_table->addRow([_('Possible duplicates'), [
		_s('new: %1$s, ', $duplicates['new'] ?? 0),
		(new CLink(_s('%1$s pairs in the graph', $duplicates['pairs'] ?? 0),
			(new CUrl('zabbix.php'))->setArgument('action', 'topology.view')->setArgument('only_duplicates', 1)
		))->setId('topology-lastrun-duplicates')
	]]);

	// a run from before the key `neighbors` (D228) has no such line
	if (isset($summary['neighbors'])) {
		// the outcomes of a run in the two groups that the filter "Show" of the list has (D218)
		$counts = [];

		foreach (['used' => [CTopologyRunSummary::OUTCOMES_USED, CTopologyRunSummary::SHOW_USED],
				'not-used' => [CTopologyRunSummary::OUTCOMES_NOT_USED, CTopologyRunSummary::SHOW_NOT_USED]] as $id => [$outcomes, $show]) {
			$count = array_sum(array_intersect_key($summary['neighbors'], array_flip($outcomes)));
			$counts[$id] = (new CLink((string) $count, $list_url(['filter_show' => $show])))->setId('topology-lastrun-'.$id);
		}

		$summary_table->addRow([_('Neighbors'), [
			$counts['used'], ' '._('used').', ', $counts['not-used'], ' '._('not used'), NBSP(), NBSP(),
			new CLink(_('All neighbors'), $list_url())
		]]);
	}
}

$body = [
	(new CDiv([new CTag('h4', true, _('Run summary')), $summary_table]))->setId('topology-lastrun-summary-block')
];

// ---- needs attention ----
$crash = $data['crash'];

if ($summary !== null || $crash !== null) {
	$attention_table = (new CTableInfo())
		->setId('topology-lastrun-attention')
		->setNoDataMessage(_('Nothing needs attention'))
		->setHeader([_('Host'), _('Rule'), _('Problem'), _('Count')]);
	$problem_labels = [
		CTopologyRunSummary::ATTENTION_REPORTER_SKIPPED => _('Reporter skipped'),
		CTopologyRunSummary::ATTENTION_REPORTER_FAILED => _('Reporter failed'),
		CTopologyRunSummary::ATTENTION_LOCAL_PORT_UNRESOLVED => _('Local port not found'),
		CTopologyRunSummary::ATTENTION_ROWS_NO_IDENTITY => _('Rows without identity'),
		CTopologyRunSummary::ATTENTION_ROWS_CHASSIS_INVALID => _('Rows with a chassis ID that is not a MAC'),
		CTopologyRunSummary::ATTENTION_DECISION_CONFLICT => _('Decision refused'),
		CTopologyRunSummary::ATTENTION_DECISION_AMBIGUOUS => _('Decision finds several Devices'),
		CTopologyRunSummary::ATTENTION_DECISION_NOT_APPLIED => _('Decision not applied'),
		CTopologyRunSummary::ATTENTION_DECISION_UNRECORDED => _('Dismissals without a record'),
		CTopologyRunSummary::ATTENTION_SNAPSHOT_OLD => _('Old data'),
		CTopologyRunSummary::ATTENTION_PORT_LIMIT => _('Too many neighbors'),
		CTopologyRunSummary::ATTENTION_PORTS_DISAGREE => _('PORTS rules disagree')
	];
	$host_link = static fn (string $name, $hostid): CLink => new CLink($name, (new CUrl('zabbix.php'))
		->setArgument('action', 'popup')->setArgument('popup', 'host.edit')->setArgument('hostid', $hostid));
	$rule_link = static fn (string $name, $itemid): CLink => new CLink($name, (new CUrl('zabbix.php'))
		->setArgument('action', 'popup')->setArgument('popup', 'lldrule.edit')->setArgument('itemid', $itemid)
		->setArgument('context', 'host'));

	// after a crash the run that stopped comes first, with the rules of its host: the administrator sees which one to disable. A crash in a global step names no host: "Error" says it once
	if ($crash !== null && $crash['stage'] !== '') {
		$step_words = ['passA' => _('reading the Devices and ports'), 'passB' => _('reading the neighbors')];
		$attention_table->addRow([
			$crash['hostid'] === null ? '' : $host_link($crash['host'], $crash['hostid']),
			'',
			// a mark whose host is gone or unreadable names no host: the line says that it was a reporter
			_s($crash['hostid'] === null
					? 'The run stopped at a reporter while %1$s, or right after it'
					: 'The run stopped while %1$s, or right after it',
				$step_words[$crash['stage']] ?? $crash['stage']
			),
			''
		]);
		$states = [
			'unchanged' => _('data unchanged since the crash'),
			'changed' => _('data changed since the crash'),
			'unavailable' => _('data not available')
		];

		foreach ($crash['rules'] as $rule) {
			$attention_table->addRow(['', $rule_link($rule['name'], $rule['itemid']), $states[$rule['state']] ?? $states['unavailable'], '']);
		}
	}

	foreach ($summary['attention'] ?? [] as $line) {
		$host = $line['host'] === null ? '' : $host_link($line['host'], $line['hostid']);
		$rule = $line['itemid'] === null ? '' : $rule_link($line['rule'] ?? '#'.$line['itemid'], $line['itemid']);
		// the time of an old snapshot in the time zone of the user (the text of the run has the time zone of the process)
		$problem = $line['kind'] === CTopologyRunSummary::ATTENTION_SNAPSHOT_OLD && ($line['clock'] ?? null) !== null
			? _s('Old data from %1$s', zbx_date2str(DATE_TIME_FORMAT_SECONDS, (int) $line['clock']))
			: ($problem_labels[$line['kind']] ?? $line['kind']).': '.$line['reason'];
		// the count of a line about a rule opens the observations of that rule (of its host: rules of several hosts have one name)
		$count = $line['itemid'] === null || $line['rule'] === null
			? $line['count']
			: new CLink((string) $line['count'], $list_url(['filter_hostids' => [$line['hostid']], 'filter_rule' => $line['rule']]));
		$attention_table->addRow([$host, $rule, $problem, $count]);
	}
	$body[] = (new CDiv([new CTag('h4', true, _('Needs attention')), $attention_table]))->setId('topology-lastrun-attention-block');
}

$output = [
	'header' => _('Last run'),
	'body' => (new CDiv($body))->toString(),
	'buttons' => [['title' => _('Close'), 'class' => 'btn-alt js-cancel', 'cancel' => true, 'action' => 'return true;']]
];

if (($messages = getMessages()) !== null) {
	$output['messages'] = $messages->toString();
}

if ($data['user']['debug_mode'] == GROUP_DEBUG_MODE_ENABLED) {
	CProfiler::getInstance()->stop();
	$output['debug'] = CProfiler::getInstance()->make()->toString();
}

echo json_encode($output);
