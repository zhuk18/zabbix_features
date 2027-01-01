<?php
/**
 * Task 164 (FR-C A-1): the topology controllers check the role element Monitoring > Topology (CRoleHelper::UI_MONITORING_TOPOLOGY), which a real session reads from the table role_rule. The tests that run a
 * controller with a hand-made CWebUser::$data have no such table: this file puts the rules of the standard roles 2 (Admin) and 3 (Super admin) in the cache of CRoleHelper, the element on, so a test user with
 * 'roleid' => '3' (or '2') has it. Nothing is written to the database.
 */
(static function (): void {
	$property = new ReflectionProperty(CRoleHelper::class, 'roles');
	$property->setAccessible(true);
	$roles = $property->getValue();

	foreach (['2' => USER_TYPE_ZABBIX_ADMIN, '3' => USER_TYPE_SUPER_ADMIN] as $roleid => $type) {
		$roles[$roleid] = ['type' => $type, 'rules' => [CRoleHelper::UI_MONITORING_TOPOLOGY => true, CRoleHelper::ACTIONS_MANAGE_TOPOLOGY => true]];      // the page's writes need both (access spec §4)
	}

	$property->setValue(null, $roles);
})();
