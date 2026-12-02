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

	/**
	 * @throws APIException
	 */
	protected static function notImplemented(): void {
		self::exception(ZBX_API_ERROR_PARAMETERS, _('Not implemented.'));
	}
}
