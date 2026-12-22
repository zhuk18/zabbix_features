<?php

/**
 * IngestDb — the database connection of the run, over the database layer of the Zabbix frontend (task 157 part 1; D43; FR-0 open question 13).
 *
 * The run connects as the frontend does: `ui/conf/zabbix.conf.php` (CConfigFile), the Vault credentials, the TLS settings and the schema of the frontend, `DBconnect()` / `MysqlDbBackend`, and every statement
 * goes through `DBselect()` / `DBexecute()`. No PDO is used (the web image has `mysqli` and `pgsql` and no PDO). The class has the few methods of PDO that the run uses (`prepare`, `query`, `exec`, the
 * transaction calls, `lastInsertId`, `getAttribute`) and its statement has `execute`, `fetch`, `fetchAll`, `fetchColumn` and `rowCount`, so no other code of the run changes. The frontend's layer has
 * no server-side prepare: a placeholder `?` is replaced by the escaped value (`zbx_dbstr()`) when the statement is executed, as PDO does with emulated prepares (the run used those).
 *
 * The run keeps two connections (the run lock and its heartbeat must not wait for the transactions of the run): the layer has one global handle `$DB['DB']`, so each call puts the handle of its own
 * connection there first (`IngestDb::on()`); nothing else uses the global while a run works.
 *
 * Errors: the layer returns false and writes a PHP warning ("Error in query [...] [...]"); the class turns the warning into `IngestDbException` (the run relied on PDO exceptions). Only MySQL and MariaDB
 * are supported (the prototype); PostgreSQL is refused with a message.
 */
class IngestDbException extends RuntimeException {
}

class IngestDb {
	// the values of the constants of PDO, so that the code that runs on a PDO of a test and on this class reads the same
	public const FETCH_ASSOC = 2;
	public const FETCH_NUM = 3;
	public const FETCH_COLUMN = 7;
	public const FETCH_KEY_PAIR = 12;
	public const ATTR_DRIVER_NAME = 16;

	public static int $queries = 0;
	/** called after a rollback: the data of the run that was written inside the transaction is undone (IngestData::invalidate(), task 154) */
	public static ?Closure $on_rollback = null;
	/** called when the fence is not ours (D101): the run stops; it does not return (ingest.php) */
	public static ?Closure $on_fence_lost = null;

	/** @var mysqli the handle of this connection */
	private $handle;
	private bool $in_transaction = false;
	/** the token of the run (D101, task 192): when set, every transaction starts with the check of the fence, `topo_run_mark.owner` (a row lock, held to the end of the transaction) */
	private ?string $fence_owner = null;
	/** the statements of the run are counted (stats.sql_queries) and profiled; those of the connection of the run lock are not (as they were not with PDO) */
	private bool $measured = true;
	private static bool $loaded = false;

	/**
	 * Loads the layer of the frontend: the constants, the translation function, the database functions, the classes of the layer and the topology classes that the page and the run share (`include/classes/topology`: CTopologyRunSummary, CTopologyDecisionRules, CTopologyAddress; the run does not name their files, the autoloader of the frontend finds them); turns the warnings of the layer into exceptions.
	 *
	 * @param string $ui  the directory `ui` of the frontend
	 */
	public static function load(string $ui): void {
		if (self::$loaded) {
			return;
		}
		set_include_path(get_include_path().PATH_SEPARATOR.$ui);
		require_once $ui.'/include/classes/core/CAutoloader.php';
		foreach (['defines', 'gettextwrapper', 'func', 'db'] as $file) {
			require_once $ui.'/include/'.$file.'.inc.php';
		}
		$loader = new CAutoloader();
		$loader->addNamespace('', array_map(static fn (string $path): string => $ui.'/include/classes/'.$path,
			['api', 'api/services', 'api/helpers', 'core', 'data', 'db', 'debug', 'helpers', 'vaults', 'user', 'setup', 'parsers', 'parsers/results', 'topology']));
		$loader->register();
		// the layer reports an error in a statement with a warning of its own and returns false: it is an exception here
		set_error_handler(static function (int $level, string $message): bool {
			if ($level === E_USER_WARNING && str_starts_with($message, 'Error in query')) {
				throw new IngestDbException($message);
			}

			return false;
		});
		self::$loaded = true;
	}

	/**
	 * The settings of the frontend: `ui/conf/zabbix.conf.php`, with the credentials from Vault when the file says so (as ZBase does). $override changes the server, the port, the database, the user and
	 * the password (the lab and the tests: `--pdo-dsn`, `--pdo-user`, `--pdo-password`).
	 *
	 * @return array  the array `$DB` of the frontend
	 */
	public static function settings(string $config_file, array $override = []): array {
		$config = (new CConfigFile($config_file))->load();
		$settings = $config['DB'];
		if ($override === [] && ($settings['VAULT'] ?? '') !== '') {
			$vault = match ($settings['VAULT']) {
				CVaultCyberArk::NAME => new CVaultCyberArk($settings['VAULT_URL'], $settings['VAULT_PREFIX'], $settings['VAULT_DB_PATH'], $settings['VAULT_CERT_FILE'], $settings['VAULT_KEY_FILE']),
				CVaultHashiCorp::NAME => new CVaultHashiCorp($settings['VAULT_URL'], $settings['VAULT_PREFIX'], $settings['VAULT_DB_PATH'], $settings['VAULT_TOKEN'], $settings['VAULT_APP_ROLE_ID'], $settings['VAULT_APP_SECRET_ID']),
				default => null
			};
			$credentials = $vault?->getCredentials();
			if ($credentials === null) {
				throw new IngestDbException('Unable to load database credentials from Vault.');
			}
			$settings['USER'] = $credentials['user'];
			$settings['PASSWORD'] = $credentials['password'];
		}

		return $override + $settings;
	}

	/**
	 * The override of the settings that `--pdo-dsn`, `--pdo-user` and `--pdo-password` (TOPOLOGY_PDO_*) give: the server, the port, the database, the user and the password. The DSN is read for `host`,
	 * `port`, `dbname` and `unix_socket` (a socket is the default socket of mysqli, set here). No DSN and no user: no override (the settings of the frontend are used as they are).
	 *
	 * @return array  a part of `$DB`, empty for no override
	 */
	public static function overrideFrom(?string $dsn, ?string $user, string $password): array {
		if (!$dsn && !$user) {
			return [];
		}
		$parts = [];
		foreach (explode(';', preg_replace('/^[a-z]+:/', '', (string) $dsn)) as $part) {
			[$name, $value] = array_pad(explode('=', $part, 2), 2, '');
			$parts[trim($name)] = $value;
		}
		$socket = $parts['unix_socket'] ?? '';
		if ($socket !== '') {
			ini_set('mysqli.default_socket', $socket);
		}

		return array_filter(['SERVER' => $parts['host'] ?? ($socket !== '' ? 'localhost' : null), 'PORT' => $parts['port'] ?? '0', 'DATABASE' => $parts['dbname'] ?? null,
			'USER' => $user, 'PASSWORD' => $password, 'ENCRYPTION' => false], static fn ($value): bool => $value !== null);
	}

	/**
	 * Opens a connection with the layer of the frontend. $verify = false skips the checks of the frontend (the version of the database, the table `settings`) for a test database that has only the tables of
	 * the topology.
	 */
	public static function connect(array $settings, bool $verify = true): self {
		global $DB;
		if (($settings['TYPE'] ?? '') !== 'MYSQL') {
			throw new IngestDbException('The run supports MySQL and MariaDB in this prototype (the database type of the frontend is '.($settings['TYPE'] ?? '?').').');
		}
		$kept = $DB['DB'] ?? null;      // the connection that is open already stays the one of its object
		$DB = $settings;
		unset($DB['DB']);
		if ($verify) {
			$error = '';
			if (!DBconnect($error)) {
				$DB['DB'] = $kept;
				throw new IngestDbException('Cannot connect to the database: '.$error);
			}
		}
		else {
			$DB['TRANSACTIONS'] = 0;
			$DB['TRANSACTION_NO_FAILED_SQLS'] = true;
			$DB['SELECT_COUNT'] = 0;
			$DB['EXECUTE_COUNT'] = 0;
			$backend = new MysqlDbBackend();
			$DB['DB'] = $backend->connect($DB['SERVER'], $DB['PORT'], $DB['USER'], $DB['PASSWORD'], $DB['DATABASE'], $DB['SCHEMA'] ?? '');
			if ($DB['DB'] === null) {
				$DB['DB'] = $kept;
				throw new IngestDbException('Cannot connect to the database: '.$backend->getError());
			}
			$backend->init();
		}
		$db = new self();
		$db->handle = $DB['DB'];
		$DB['DB'] = $kept;

		return $db;
	}

	public function unmeasured(): self {
		$this->measured = false;

		return $this;
	}

	public function measured(): bool {
		return $this->measured;
	}

	/** Puts the handle of this connection where the functions of the layer read it. */
	private function on(): void {
		global $DB;
		$DB['DB'] = $this->handle;
	}

	/** Runs a statement through the layer; returns the result of a SELECT, or the number of the rows that a statement changed. */
	public function run(string $sql): mysqli_result|int {
		$this->on();
		if (preg_match('/^\s*(SELECT|SHOW|WITH|EXPLAIN|DESCRIBE)\b/i', $sql) === 1) {
			$result = DBselect($sql);
			if ($result === false) {
				throw new IngestDbException('Error in query ['.$sql.'] ['.mysqli_error($this->handle).']');
			}

			return $result;
		}
		if (!DBexecute($sql)) {
			throw new IngestDbException('Error in query ['.$sql.'] ['.mysqli_error($this->handle).']');
		}

		return mysqli_affected_rows($this->handle);
	}

	public function escape(string $value): string {
		$this->on();

		return zbx_dbstr($value);
	}

	public function prepare(string $sql): IngestDbStatement {
		return new IngestDbStatement($this, $sql);
	}

	public function exec(string $statement): int|false {
		$this->measured && self::$queries++;
		$at = microtime(true);
		$rows = $this->run($statement);
		if ($this->measured && IngestProfile::$on) {
			IngestProfile::statement($statement, microtime(true) - $at, is_int($rows) ? $rows : 0);
		}

		return is_int($rows) ? $rows : 0;
	}

	public function query(string $query): IngestDbStatement {
		$this->measured && self::$queries++;
		$at = microtime(true);
		$statement = new IngestDbStatement($this, $query);
		$statement->open($query);
		if ($this->measured && IngestProfile::$on) {
			IngestProfile::statement($query, microtime(true) - $at, $statement->rowCount());
		}

		return $statement;
	}

	public function lastInsertId(?string $name = null): string|false {
		return (string) mysqli_insert_id($this->handle);
	}

	public function getAttribute(int $attribute): mixed {
		return $attribute === self::ATTR_DRIVER_NAME ? 'mysql' : null;
	}

	/** From now on every transaction of this connection checks the fence against $token (null: no check). Every begin of the run goes through beginTransaction(). */
	public function fenceOwner(?string $token): void {
		$this->fence_owner = $token;
	}

	// the transaction calls are not statements of the count; with --profile the commit is a write (the flush of the log), begin and rollback are coordination
	public function beginTransaction(): bool {
		$at = microtime(true);
		$this->run('BEGIN');
		$this->in_transaction = true;
		$this->measured && IngestProfile::$on && IngestProfile::statement('BEGIN', microtime(true) - $at, 0, 'coord');
		if ($this->fence_owner !== null) {
			// D101: the first statement of the transaction. A different value (or no row): another run holds the lease now; this transaction writes nothing and the run stops
			$at = microtime(true);
			$result = $this->run('SELECT owner FROM topo_run_mark WHERE id = 1 FOR UPDATE');
			$row = mysqli_fetch_row($result);
			$result->free();
			$this->measured && IngestProfile::$on && IngestProfile::statement('SELECT owner FROM topo_run_mark WHERE id = 1 FOR UPDATE', microtime(true) - $at, 0, 'coord');
			if ($row === null || $row === false || (string) $row[0] !== $this->fence_owner) {
				$this->fence_owner = null;
				$this->rollBack();
				if (self::$on_fence_lost !== null) {
					(self::$on_fence_lost)();
				}
				throw new IngestDbException('Lost the run lock at the fence');
			}
		}

		return true;
	}

	public function commit(): bool {
		$at = microtime(true);
		$this->run('COMMIT');
		$this->in_transaction = false;
		$this->measured && IngestProfile::$on && IngestProfile::statement('COMMIT', microtime(true) - $at, 0, 'write');

		return true;
	}

	public function rollBack(): bool {
		$at = microtime(true);
		$this->run('ROLLBACK');
		$this->in_transaction = false;
		self::$on_rollback !== null && (self::$on_rollback)();
		$this->measured && IngestProfile::$on && IngestProfile::statement('ROLLBACK', microtime(true) - $at, 0, 'coord');

		return true;
	}

	public function inTransaction(): bool {
		return $this->in_transaction;
	}
}

class IngestDbStatement implements IteratorAggregate {
	public string $queryString;

	private IngestDb $db;
	private ?mysqli_result $result = null;
	private int $affected = 0;
	/** @var string[] the PHP kind of each column of the result: 'int', 'float' or 'string' (PDO returns the native types for the numbers) */
	private array $kinds = [];

	public function __construct(IngestDb $db, string $sql) {
		$this->db = $db;
		$this->queryString = $sql;
	}

	/** The statement with the values in the place of the placeholders `?` (a `?` inside a quoted text is no placeholder). */
	public function bind(string $sql, array $params): string {
		$out = '';
		$next = 0;
		$length = strlen($sql);
		for ($i = 0; $i < $length; $i++) {
			$char = $sql[$i];
			if ($char === "'" || $char === '"' || $char === '`') {
				$end = $i + 1;
				while ($end < $length && $sql[$end] !== $char) {
					$end += $sql[$end] === '\\' && $char !== '`' ? 2 : 1;
				}
				$out .= substr($sql, $i, $end - $i + 1);
				$i = $end;
			}
			elseif ($char === '?') {
				if (!array_key_exists($next, $params)) {
					throw new IngestDbException('A statement has more placeholders than values: '.$sql);
				}
				$value = $params[$next++];
				// as PDO with emulated prepares does for `execute($params)`: every value is a string literal ('5', not 5; true is '1', false is ''), NULL is NULL: a number compared with a text column or with
				// a JSON text must not be compared as a number
				$out .= $value === null ? 'NULL' : $this->db->escape(is_bool($value) ? ($value ? '1' : '') : (string) $value);
			}
			else {
				$out .= $char;
			}
		}
		if ($next !== count($params)) {
			throw new IngestDbException('A statement has fewer placeholders than values: '.$sql);
		}

		return $out;
	}

	public function execute(?array $params = null): bool {
		$measured = $this->db->measured();
		$measured && IngestDb::$queries++;
		$sql = $params === null || $params === [] ? $this->queryString : $this->bind($this->queryString, array_values($params));
		$at = $measured && IngestProfile::$on ? microtime(true) : 0.0;
		$this->open($sql);
		if ($measured && IngestProfile::$on) {
			IngestProfile::statement($this->queryString, microtime(true) - $at, $this->rowCount());
		}

		return true;
	}

	/** Runs the statement text and keeps its result. */
	public function open(string $sql): void {
		$this->result?->free();
		$result = $this->db->run($sql);
		$this->kinds = [];
		if ($result instanceof mysqli_result) {
			$this->result = $result;
			$this->affected = 0;
			foreach ($result->fetch_fields() as $field) {
				$this->kinds[] = match ($field->type) {
					MYSQLI_TYPE_TINY, MYSQLI_TYPE_SHORT, MYSQLI_TYPE_LONG, MYSQLI_TYPE_LONGLONG, MYSQLI_TYPE_INT24, MYSQLI_TYPE_YEAR => 'int',
					MYSQLI_TYPE_FLOAT, MYSQLI_TYPE_DOUBLE => 'float',
					default => 'string'
				};
			}
		}
		else {
			$this->result = null;
			$this->affected = $result;
		}
	}

	private function typed(array $row): array {
		$i = 0;
		foreach ($row as $key => $value) {
			if ($value !== null && ($kind = $this->kinds[$i] ?? 'string') !== 'string') {
				$row[$key] = $kind === 'int' ? (is_numeric($value) && $value <= PHP_INT_MAX ? (int) $value : $value) : (float) $value;
			}
			$i++;
		}

		return $row;
	}

	public function fetch(int $mode = IngestDb::FETCH_ASSOC): array|false {
		if ($this->result === null) {
			return false;
		}
		$row = $mode === IngestDb::FETCH_NUM ? $this->result->fetch_row() : $this->result->fetch_assoc();

		return $row === null || $row === false ? false : $this->typed($row);
	}

	public function fetchAll(int $mode = IngestDb::FETCH_ASSOC, int $column = 0): array {
		$rows = [];
		if ($mode === IngestDb::FETCH_COLUMN) {
			while (($row = $this->fetch(IngestDb::FETCH_NUM)) !== false) {
				$rows[] = $row[$column] ?? null;
			}

			return $rows;
		}
		if ($mode === IngestDb::FETCH_KEY_PAIR) {
			while (($row = $this->fetch(IngestDb::FETCH_NUM)) !== false) {
				$rows[$row[0]] = $row[1];
			}

			return $rows;
		}
		while (($row = $this->fetch($mode)) !== false) {
			$rows[] = $row;
		}

		return $rows;
	}

	public function fetchColumn(int $column = 0): mixed {
		$row = $this->fetch(IngestDb::FETCH_NUM);

		return $row === false ? false : (array_key_exists($column, $row) ? $row[$column] : false);      // a NULL column is null, no row is false (PDO)
	}

	public function rowCount(): int {
		return $this->result !== null ? (int) $this->result->num_rows : $this->affected;
	}

	public function closeCursor(): bool {
		$this->result?->free();
		$this->result = null;

		return true;
	}

	public function getIterator(): Iterator {
		while (($row = $this->fetch()) !== false) {
			yield $row;
		}
	}
}
