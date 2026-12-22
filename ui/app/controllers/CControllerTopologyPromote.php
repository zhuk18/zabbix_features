<?php

class CControllerTopologyPromote extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}	
	protected function checkInput(): bool {
		return $this->validateJsonInput([
			'id' => 'required|id',
			'target_type' => 'required|string',
			'target_id' => 'required|id'
		]);
	}
	// Promote to a proxy: Super admin only (a proxy has no write permission for other users in Zabbix, topology-5-access-control.md §1, §4)
	protected function checkPermissions(): bool {
		return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY) && ($this->getInput('target_type') !== 'proxy' || CWebUser::getType() == USER_TYPE_SUPER_ADMIN);
	}
	protected function doAction() {
		try {
			// task 172 (access spec §4 "Associate with a host"): Manage topology and read-write on the host, for a user who is not a Super admin
			if ($this->getInput('target_type') === 'host' && CWebUser::getType() != USER_TYPE_SUPER_ADMIN) {
				if (!$this->checkAccess(CRoleHelper::ACTIONS_MANAGE_TOPOLOGY)
						|| !API::Host()->get(['output' => [], 'hostids' => [$this->getInput('target_id')], 'editable' => true])) {
					throw new Exception(_('No permissions to referred object or it does not exist!'));
				}
			}

			CTopologyRunRow::guard(fn () => CTopologyPrototype::promote($this->getInput('id'), $this->getInput('target_type'),
				$this->getInput('target_id')));
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true])]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => ['messages' => [$exception->getMessage()]]
			])]));
		}
	}
}