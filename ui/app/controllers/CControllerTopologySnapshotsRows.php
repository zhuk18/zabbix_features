<?php

/**
 * GET topology.snapshots.rows (UI spec 0.5 §11 `GET /topo/snapshots/rows`, D93; FR-C V-26 release 2, the popup "Rows" of the Snapshots view): the rows of the snapshot of one topology rule.
 *
 * Required: itemid. The answer has the fields of the row of the rule in `GET /topo/snapshots` (`snapshot`), `rows` (at most ROWS_LIMIT, as stored: the field names of model §5.3, the stored order) and `rows_count`
 * (the count of all rows), and for the header of the popup `sections_label`, `rows_dropped` (of all sources), `clock_text` and `reasons` (the lines of the list: why the snapshot is empty or partial). The rows are read through `topologysnapshot.get` (`selectRows`, `limitSelects`, API spec §5.5), not by SQL of this endpoint: one set of rules for the page and the API. An item that is no
 * topology rule, or a rule without a snapshot (state `none`): {"error": {"title", "messages"}} "not found". Only for a Super admin, as the list is. JSON only. Every string in the answer comes from the network
 * (a value of a row, a host name, a rule name) and is data: whoever renders it must insert it as text (FR-C V-8).
 */
class CControllerTopologySnapshotsRows extends CController {
	use CTopologyJsonInput;

	public const ROWS_LIMIT = 1000;

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		return $this->validateJsonInput(['itemid' => 'required|id']);
	}

	protected function checkPermissions(): bool {
		return CWebUser::getType() == USER_TYPE_SUPER_ADMIN && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY);
	}

	protected function doAction() {
		$answer = self::read((string) $this->getInput('itemid'));
		$flags = JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE;

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode($answer ?? [
			'error' => ['title' => _('Not found'), 'messages' => [_('The rule has no snapshot or is not a topology rule.')]]
		], $flags)]));
	}

	/**
	 * @return array|null  null: no such rule, or no snapshot
	 */
	public static function read(string $itemid): ?array {
		// the row of the rule as the list gives it: the list of its host, one row picked (a host has a few topology rules)
		$host = DBfetch(DBselect('SELECT hostid FROM items WHERE itemid='.zbx_dbstr($itemid).' AND EXISTS (SELECT NULL FROM topology_prototype tp WHERE tp.itemid=items.itemid AND tp.discover=0)'));

		if (!$host) {
			return null;
		}

		$snapshot = null;
		$page = 1;

		do {
			$list = CTopologyPrototype::getSnapshots(null, (string) $host['hostid'], $page, 1000);

			foreach ($list['snapshots'] as $row) {
				if ($row['itemid'] === $itemid) {
					$snapshot = $row;
					break 2;
				}
			}

			$page++;
		} while ($list['total'] > ($page - 1) * 1000);

		if ($snapshot === null || $snapshot['state'] === 'none') {
			return null;
		}

		$rows = API::TopologySnapshot()->get(['itemids' => [$itemid], 'output' => ['itemid'], 'selectRows' => 'extend', 'limitSelects' => self::ROWS_LIMIT]);
		$count = API::TopologySnapshot()->get(['itemids' => [$itemid], 'output' => ['itemid'], 'selectRows' => 'count']);

		if (!$rows || !$count) {
			return null;
		}

		return ['snapshot' => $snapshot, 'sections_label' => CTopologySection::sectionsLabel($snapshot['sections']),
			'rows_dropped' => array_sum(array_column($snapshot['sources'], 'rows_dropped')), 'clock_text' => zbx_date2str(DATE_TIME_FORMAT_SECONDS, (int) $snapshot['clock']), 'reasons' => CTopologyPrototype::snapshotReasons($snapshot),
			'rows' => $rows[0]['rows'], 'rows_count' => (int) $count[0]['rows'], 'rows_limit' => self::ROWS_LIMIT];
	}
}
