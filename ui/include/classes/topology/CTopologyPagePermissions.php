<?php declare(strict_types = 0);
/*
** Zabbix topology: what the endpoints of the Topology page require.
**/

/**
 * The data and write endpoints that only the Topology page calls require what the page itself requires (CControllerTopologyView): the type Super admin and the UI element; a write also *Manage topology*
 * (access spec §4: the page's controllers refuse the guest user and check the user type and the role rule themselves, the API checks them only for a call from outside). The page's readers do not restrict what they read, so no
 * other user type may reach them.
 */
trait CTopologyPagePermissions {

	private function mayReadTopologyPage(): bool {
		return !CWebUser::isGuest() && CWebUser::getType() == USER_TYPE_SUPER_ADMIN && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY);
	}

	private function mayChangeTopology(): bool {
		return $this->mayReadTopologyPage() && $this->checkAccess(CRoleHelper::ACTIONS_MANAGE_TOPOLOGY);
	}
}
