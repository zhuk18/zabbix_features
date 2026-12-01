<?php
/**
 * Task 154 part 5: TopologyNormalize::clean() with its fast path gives what the loop of §4.5 steps 2-5 gave, for 300 000 random strings made of the characters that the steps act on
 * (white space, NUL, the three pairs of quotes, the bytes of U+201C and U+201D) and of letters. No database. Usage: test_clean_fast_path.php
 */
require __DIR__.'/ingest/TopologyNormalize.php';

function old_clean(string $value): ?string {
	$white = " \t\n\x0B\f\r";
	do {
		$before = $value;
		$value = trim(rtrim($value, "\0"), $white);
		foreach ([['"', '"'], ["'", "'"], ["\u{201C}", "\u{201D}"]] as [$left, $right]) {
			if (strlen($value) >= strlen($left) + strlen($right) && str_starts_with($value, $left) && str_ends_with($value, $right)) {
				$value = trim(substr($value, strlen($left), strlen($value) - strlen($left) - strlen($right)), $white);
				break;
			}
		}
	} while ($value !== $before);

	return $value === '' ? null : $value;
}

mt_srand(7);
$alphabet = ['a', 'b', '1', ' ', "\t", "\n", "\0", '"', "'", "\u{201C}", "\u{201D}", "\xE2", "\x9D", "\x80", ':', '-'];
$bad = [];
$count = 300000;
for ($i = 0; $i < $count; $i++) {
	$text = '';
	for ($j = mt_rand(0, 7); $j > 0; $j--) {
		$text .= $alphabet[mt_rand(0, count($alphabet) - 1)];
	}
	if (old_clean($text) !== TopologyNormalize::clean($text)) {
		$bad[] = bin2hex($text);
	}
}
foreach (['', 'abc', ' abc ', "\"abc\"", "\u{201C}abc\u{201D}", "abc\0\0", "\0abc", "'\"a\"'"] as $text) {
	if (old_clean($text) !== TopologyNormalize::clean($text)) {
		$bad[] = bin2hex($text);
	}
}
echo $bad ? 'FAIL: '.count($bad)." differences, first: {$bad[0]}\n" : "OK: {$count} strings and 8 fixed ones: the same as the loop\n";
exit($bad ? 1 : 0);
