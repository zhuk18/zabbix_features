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
 * The frame of the topology API services (task 164, plan D18 stage 2; API spec 0.16 §3, §7.2): each method of the services checks its `ACCESS_RULES` (the user type and the role rule, by
 * CLocalApiClient) and then fails with "Not implemented." until its stage. No method reads or writes `topo_*` yet.
 */
abstract class CTopologyApiService extends CApiService {

	/** The executor of the run (D23): replaced by the tests, CTopologyCliExecutor otherwise. */
	private static ?ITopologyExecutor $executor = null;

	public static function setExecutor(?ITopologyExecutor $executor): void {
		self::$executor = $executor;
	}

	protected static function executor(): ITopologyExecutor {
		return self::$executor ??= new CTopologyCliExecutor();
	}

	/**
	 * The run lock for a write method (API spec §6 first rule, model §6.1, FR-C O-14), the common wrapper of every write method of stage 4: takes the lock through the executor for the call's own
	 * transaction, waits up to TOPOLOGY_ACTION_WAIT seconds (5: one place, database/topology/topology_run.inc.php), then fails with "A reconciliation is in progress. Try again." (API §8), and releases the
	 * lock in every path (done, failed, exception). Nothing of the action is run when the lock is not taken.
	 *
	 * @param callable $action  the write, inside the lock and the transaction
	 *
	 * @throws APIException
	 *
	 * @return mixed  what the action returns
	 */
	protected static function withRunLock(callable $action) {
		$executor = self::executor();

		try {
			$owner = $executor->lock();
		}
		catch (CTopologyBusyException $e) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $e->getMessage());
		}

		try {
			DBstart();

			try {
				$result = $action();
			}
			catch (Throwable $e) {
				DBend(false);

				throw $e;
			}

			DBend(true);

			return $result;
		}
		finally {
			$executor->release($owner);
		}
	}

	/**
	 * @throws APIException
	 */
	protected static function notImplemented(): void {
		self::exception(ZBX_API_ERROR_PARAMETERS, _('Not implemented.'));
	}
}
