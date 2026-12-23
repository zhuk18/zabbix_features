<?php

declare(strict_types=1);

/**
 * Lab PHP helpers: load the Zabbix PHP layer (the topology classes) against the real `zabbix` database.
 *
 * The lab tool never opens a session. The topology classes need only the database layer, plus the API facade for the
 * list of visible hosts; that one call is stubbed to "every host". Nothing else of the API is reachable from here.
 *
 * The database name is read from ui/conf/zabbix.conf.php and must be `zabbix`; anything else stops the helper before
 * it connects (topology-4-lab-simulator.md "Constraints").
 */

const LAB_REQUIRED_DATABASE = 'zabbix';

$ui = realpath(__DIR__.'/../../../../ui');
chdir($ui);
set_include_path($ui);
require_once 'include/defines.inc.php';                   // zabbix.conf.php uses its constants

$conf = (static function (string $file): array {
	require $file;                                        // sets $DB['...'] entries
	return $DB ?? [];
})($ui.'/conf/zabbix.conf.php');

if (($conf['DATABASE'] ?? null) !== LAB_REQUIRED_DATABASE) {
	fwrite(STDERR, 'refusing to start: the database in zabbix.conf.php is '.json_encode($conf['DATABASE'] ?? null).
		', only "'.LAB_REQUIRED_DATABASE."\" is allowed\n");
	exit(2);
}
if (($conf['TYPE'] ?? '') !== 'MYSQL') {
	fwrite(STDERR, "the lab helpers support MySQL only\n");
	exit(2);
}

$_SERVER['REMOTE_ADDR'] = '127.0.0.1';
require_once 'include/classes/core/CAutoloader.php';

/** Stub of the API facade: the visible hosts (every host), and for the link severity and load of the derived state (model §4.8) the reads of
 * CTopologyPrototype that go through the API: items by id, the triggers in problem state of items, and the open problems of triggers. No session, no permissions. */
class API {
	/** The settings (the severity names and colours of describeSeverity()): what CApiSettingsHelper reads from the `settings` table, without a session. */
	public static function Settings() {
		return new class {
			public function get($options) {
				return CApiSettingsHelper::getParameters($options['output'] ?? null);
			}
		};
	}

	/** server/048 part 3: the page's Device list reads the names of the users that wrote a `no_host` record; the stand-in knows none (the name stays empty). */
	public static function User() {
		return new class {
			public function get($options) {
				return [];
			}
		};
	}

	public static function Item() {
		return new class {
			public function get($options) {
				$ids = array_map('intval', $options['itemids'] ?? []);
				if (!$ids) {
					return [];
				}
				$out = [];
				if (isset($options['selectTags'])) {
					foreach (DBselect('SELECT itemid FROM items WHERE itemid IN ('.implode(',', $ids).')') as $row) {
						$out[] = ['itemid' => (string) $row['itemid'], 'tags' => DBfetchArray(DBselect('SELECT tag,value FROM item_tag WHERE itemid='.(int) $row['itemid']))];
					}
					return $out;
				}
				// task 103: the load is read by CTopologyLoad::lastValues(), which needs the fields of the item that decide its window (value type, type, delay, master item); the stub gives them from the table
				foreach (DBselect('SELECT itemid,hostid,key_,value_type,type,delay,master_itemid FROM items WHERE itemid IN ('.implode(',', $ids).')') as $item) {
					$out[] = ['itemid' => (string) $item['itemid'], 'hostid' => (string) $item['hostid'], 'key_' => $item['key_'], 'value_type' => (string) $item['value_type'], 'type' => (string) $item['type'],
						'delay' => (string) $item['delay'], 'master_itemid' => (string) $item['master_itemid']];
				}
				return $out;
			}
		};
	}

	public static function Trigger() {
		return new class {
			// by items or by hosts; `monitored` and `skipDependent` (D186) are not applied by this stub
			public function get($options) {
				$by_host = array_key_exists('hostids', $options);
				$ids = array_map('intval', $options[$by_host ? 'hostids' : 'itemids'] ?? []);
				if (!$ids) {
					return [];
				}
				$out = [];
				foreach (DBselect('SELECT DISTINCT t.triggerid,f.itemid,i.hostid FROM triggers t JOIN trigger_rtdata tr ON tr.triggerid=t.triggerid JOIN functions f ON f.triggerid=t.triggerid'.
						' JOIN items i ON i.itemid=f.itemid WHERE tr.value=1 AND '.($by_host ? 'i.hostid' : 'f.itemid').' IN ('.implode(',', $ids).')') as $row) {
					$out[$row['triggerid']]['triggerid'] = (string) $row['triggerid'];
					$out[$row['triggerid']]['items'][] = ['itemid' => (string) $row['itemid']];
					$out[$row['triggerid']]['hosts'][] = ['hostid' => (string) $row['hostid']];
				}
				return array_values($out);
			}
		};
	}

	public static function Problem() {
		return new class {
			public function get($options) {
				$ids = array_map('intval', $options['objectids'] ?? []);
				if (!$ids) {
					return [];
				}
				return DBfetchArray(DBselect('SELECT objectid,severity FROM problem WHERE source=0 AND object=0 AND r_eventid IS NULL AND objectid IN ('.implode(',', $ids).')'));
			}
		};
	}

	public static function Proxy() {
		return new class {
			// every proxy is visible (the association of a Device with a Proxy reads it, task 139)
			public function get($options) {
				$where = array_key_exists('proxyids', $options) ? ($options['proxyids'] ? ' WHERE proxyid IN ('.implode(',', array_map('intval', (array) $options['proxyids'])).')' : ' WHERE 1=0') : '';
				return array_map(static fn (array $row): array => ['proxyid' => (string) $row['proxyid']], DBfetchArray(DBselect('SELECT proxyid FROM proxy'.$where.' ORDER BY proxyid')));
			}
		};
	}

	public static function Host() {
		return new class {
			// every host is visible; the filters `hostids` and `groupids` are applied as host.get applies them (the view scope uses both, model §12.1)
			public function get($options) {
				$sql = 'SELECT DISTINCT h.hostid,h.monitored_by,h.proxyid,h.proxy_groupid FROM hosts h';
				$where = [];
				if (array_key_exists('groupids', $options)) {
					$sql .= ' JOIN hosts_groups hg ON hg.hostid=h.hostid';
					$where[] = $options['groupids'] ? 'hg.groupid IN ('.implode(',', array_map('intval', (array) $options['groupids'])).')' : '1=0';
				}
				if (array_key_exists('hostids', $options)) {
					$where[] = $options['hostids'] ? 'h.hostid IN ('.implode(',', array_map('intval', (array) $options['hostids'])).')' : '1=0';
				}
				$hosts = [];
				foreach (DBselect($sql.($where ? ' WHERE '.implode(' AND ', $where) : '').' ORDER BY h.hostid') as $row) {
					// the monitoring assignment fields that CTopologyPrototype reads (getMonitoringAssignments); assigned_proxyid is runtime data, not here
					$hosts[] = ['hostid' => (string) $row['hostid'], 'monitored_by' => (string) $row['monitored_by'],
						'proxyid' => (string) ($row['proxyid'] ?? 0), 'proxy_groupid' => (string) ($row['proxy_groupid'] ?? 0), 'assigned_proxyid' => '0'];
				}
				return $hosts;
			}
		};
	}
}

foreach (['debug', 'gettextwrapper', 'defines', 'func', 'html', 'perm', 'users', 'validate', 'locales', 'translateDefines', 'db'] as $file) {
	require_once "include/{$file}.inc.php";
}
$loader = new CAutoloader();
$loader->addNamespace('', array_map(static fn (string $path): string => "{$ui}/include/classes/{$path}", [
	'api', 'api/services', 'api/helpers', 'api/item_types', 'api/managers', 'api/clients', 'api/wrappers', 'core', 'data',
	'mvc', 'db', 'debug', 'validators', 'validators/schema', 'validators/string', 'validators/object', 'helpers', 'json',
	'routing', 'controllers', 'user', 'topology', 'parsers', 'parsers/results', 'regexp', 'macros', 'items', 'triggers'
]));
$loader->addNamespace('', ["{$ui}/app/controllers"]);
$loader->register();

global $DB;
$DB = ['TYPE' => ZBX_DB_MYSQL, 'SERVER' => $conf['SERVER'] ?? 'localhost', 'PORT' => $conf['PORT'] ?? '0',
	'DATABASE' => $conf['DATABASE'], 'USER' => $conf['USER'] ?? '', 'PASSWORD' => $conf['PASSWORD'] ?? '', 'SCHEMA' => '',
	'ENCRYPTION' => false, 'TRANSACTIONS' => 0, 'TRANSACTION_NO_FAILED_SQLS' => true, 'SELECT_COUNT' => 0, 'EXECUTE_COUNT' => 0];
$backend = new MysqlDbBackend();
$DB['DB'] = $backend->connect($DB['SERVER'], $DB['PORT'], $DB['USER'], $DB['PASSWORD'], $DB['DATABASE'], $DB['SCHEMA']);
if ($backend->getError()) {
	fwrite(STDERR, 'cannot connect: '.$backend->getError()."\n");
	exit(1);
}
$backend->init();
