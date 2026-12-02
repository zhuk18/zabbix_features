<?php

/**
 * POST topology.filter.state (topology-1-model.md §12.7 "Filter in the profile", 2.118; FR-C V-1 decision 7; task 149 part 2): Apply stores the fields of the filter of the graph in the user's profile
 * (`web.topology.filter.*`, the same way as the filters of other Monitoring pages), Reset deletes them. The graph view opened without a filter in the URL reads them (CControllerTopologyView).
 * Not stored: the selection, the zoom and the positions of the nodes.
 *
 * Input: `reset` 1 (delete every key), or the fields `groupids`, `hostid`, `hops`, `duplicates`, `unlinked`.
 */
class CControllerTopologyFilterState extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput([
			'reset' => 'in 1',
			'groupids' => 'array_id',
			'hostid' => 'id',
			'hops' => 'string',
			'duplicates' => 'in 0,1',
			'unlinked' => 'in 0,1'
		]);
	}

	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	protected function doAction() {
		if ($this->hasInput('reset')) {
			CControllerTopologyView::forgetFilter();
		}
		else {
			CControllerTopologyView::keepFilter(array_values((array) $this->getInput('groupids', [])), $this->hasInput('hostid') ? (string) $this->getInput('hostid') : null,
				$this->hasInput('hops') ? (string) $this->getInput('hops') : '1', (int) $this->getInput('duplicates', 0) === 1, (int) $this->getInput('unlinked', 0) === 1);
		}

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['stored' => !$this->hasInput('reset')])]));
	}
}
