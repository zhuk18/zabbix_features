<?php declare(strict_types = 0);
/*
** Zabbix topology: the common options of the get methods (API spec §2 item 4; task 165).
**/

/**
 * The common options of a Zabbix get method over rows that a service has already built (the rows are derived objects, not a table): output, filter, search, searchByAny, startSearch,
 * excludeSearch, searchWildcardsEnabled, sortfield, sortorder, limit, preservekeys, countOutput, editable. `editable` is for the service (it removes the rows before this class sees them).
 * The keys of a row that start with `_` are not fields: they are for the filters and are never given.
 */
class CTopologyGetOptions {

	/** @throws APIException */
	private static function fail(int $code, string $message): void {
		throw new APIException($code, $message);
	}


	public const COMMON = ['output', 'filter', 'search', 'searchByAny', 'startSearch', 'excludeSearch', 'searchWildcardsEnabled', 'sortfield', 'sortorder', 'limit', 'preservekeys',
		'countOutput', 'editable'
	];

	/**
	 * @param array  $options    the call
	 * @param array  $known      the options of the method besides the common ones
	 * @param string $method     "topologydevice.get"
	 *
	 * @throws APIException
	 */
	public static function validate(array $options, array $known, string $method): array {
		$allowed = array_merge(self::COMMON, $known);

		foreach (array_keys($options) as $name) {
			if (!in_array($name, $allowed, true)) {
				self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": unexpected parameter "%2$s".', '/', $name));
			}
		}

		return $options + [
			'output' => 'extend', 'filter' => null, 'search' => null, 'searchByAny' => false, 'startSearch' => false, 'excludeSearch' => false, 'searchWildcardsEnabled' => false,
			'sortfield' => null, 'sortorder' => ZBX_SORT_UP, 'limit' => null, 'preservekeys' => false, 'countOutput' => false, 'editable' => false
		];
	}

	/** A flag of the Zabbix API: true, 1 or "1". */
	public static function flag($value): bool {
		return $value === true || $value === 1 || $value === '1' || $value === 'true';
	}

	/**
	 * @param array $rows       key => row
	 * @param array $options    validated by self::validate
	 * @param array $fields     the fields that `output: "extend"` gives (the object's fields in order)
	 * @param array $stubs      the fields that the stage does not build: asking for one is "Not implemented."
	 * @param array $text       the fields that `search` and `filter` accept; `address` is in the key `_addresses`
	 * @param string $idfield   the id field (`deviceid`) for `preservekeys`
	 *
	 * @return array|string  the rows, or the count
	 */
	public static function apply(array $rows, array $options, array $fields, array $stubs, array $text, string $idfield) {
		$output = $options['output'];

		if ($output !== 'extend' && !is_array($output)) {
			self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/output', _('an array is expected')));
		}

		if (is_array($output)) {
			foreach ($output as $field) {
				if (in_array($field, $stubs, true)) {
					self::fail(ZBX_API_ERROR_PARAMETERS, _('Not implemented.'));
				}

				if (!in_array($field, $fields, true)) {
					self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": value must be one of %2$s.', '/output', implode(', ', $fields)));
				}
			}
		}

		$allowed_filter = array_merge($text, ['address']);

		foreach (['filter', 'search'] as $name) {
			if ($options[$name] !== null) {
				if (!is_array($options[$name])) {
					self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/'.$name, _('an array is expected')));
				}

				foreach (array_keys($options[$name]) as $field) {
					if (!in_array($field, $allowed_filter, true)) {
						self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": unexpected parameter "%2$s".', '/'.$name, $field));
					}
				}
			}
		}

		if ($options['filter']) {
			$rows = array_filter($rows, static function (array $row) use ($options): bool {
				foreach ($options['filter'] as $field => $values) {
					if ($values === null) {
						continue;
					}

					$values = array_map('strval', (array) $values);
					$have = $field === 'address' ? ($row['_addresses'] ?? []) : [(string) ($row[$field] ?? '')];

					if (!array_intersect($have, $values)) {
						return false;
					}
				}

				return true;
			});
		}

		if ($options['search']) {
			$any = self::flag($options['searchByAny']);
			$start = self::flag($options['startSearch']);
			$exclude = self::flag($options['excludeSearch']);
			$wild = self::flag($options['searchWildcardsEnabled']);
			$rows = array_filter($rows, static function (array $row) use ($options, $any, $start, $exclude, $wild): bool {
				$matches = [];

				foreach ($options['search'] as $field => $patterns) {
					if ($patterns === null) {
						continue;
					}

					$have = $field === 'address' ? ($row['_addresses'] ?? []) : [(string) ($row[$field] ?? '')];
					$found = false;

					foreach ((array) $patterns as $pattern) {
						$pattern = (string) $pattern;

						foreach ($have as $value) {
							if ($wild && strpbrk($pattern, '*') !== false) {
								$regex = '/'.($start ? '^' : '').str_replace('\*', '.*', preg_quote($pattern, '/')).'/iu';
								$hit = preg_match($regex, $value) === 1;
							}
							else {
								$hit = $start ? stripos($value, $pattern) === 0 : stripos($value, $pattern) !== false;
							}

							if ($hit) {
								$found = true;
								break 2;
							}
						}
					}

					$matches[] = $exclude ? !$found : $found;
				}

				if (!$matches) {
					return true;
				}

				return $any ? in_array(true, $matches, true) : !in_array(false, $matches, true);
			});
		}

		if (self::flag($options['countOutput'])) {
			return (string) count($rows);
		}

		if ($options['sortfield'] !== null) {
			$sortfields = (array) $options['sortfield'];
			$sortorders = (array) $options['sortorder'];

			foreach ($sortfields as $field) {
				if (!in_array($field, $fields, true) || in_array($field, $stubs, true)) {
					self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": value must be one of %2$s.', '/sortfield', implode(', ', $fields)));
				}
			}

			uasort($rows, static function (array $a, array $b) use ($sortfields, $sortorders): int {
				foreach ($sortfields as $i => $field) {
					$left = $a[$field] ?? '';
					$right = $b[$field] ?? '';
					$cmp = is_numeric($left) && is_numeric($right) ? $left <=> $right : strnatcasecmp((string) $left, (string) $right);

					if ($cmp !== 0) {
						return ($sortorders[$i] ?? $sortorders[0] ?? ZBX_SORT_UP) === ZBX_SORT_DOWN ? -$cmp : $cmp;
					}
				}

				return 0;
			});
		}

		if ($options['limit'] !== null) {
			$rows = array_slice($rows, 0, (int) $options['limit'], true);
		}

		$out = [];

		foreach ($rows as $key => $row) {
			$object = [];

			foreach (is_array($output) ? $output : $fields as $field) {
				$object[$field] = $row[$field];
			}

			$out[$key] = $object;
		}

		return self::flag($options['preservekeys']) ? $out : array_values($out);
	}
}
