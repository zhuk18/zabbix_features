/* The settle timer of the topology data (src/zabbix_server/lld/lld_settle.c, server/033), on a clock of the test. Built and run by test_lld_settle.py. */
#include "lld_settle.h"

#include "zbxcommon.h"

static int	failures = 0;

#define CHECK(condition, text)	do { if (!(condition)) { printf("FAIL: %s\n", text); failures++; } } while (0)
#define N	30
#define M	300

/* one change at each time of the list (-1 ends it), the timer looked at every second up to `end`; the times of the requests are written to `at` */
static int	play(const int *changes, int period, int stream_end, int end, int *at, int at_max)
{
	zbx_lld_settle_t	st = {0, 0};
	int			num = 0, next = 0;

	for (int now = 1000; now <= 1000 + end; now++)
	{
		if (NULL != changes)
		{
			while (-1 != changes[next] && 1000 + changes[next] == now)
			{
				zbx_lld_settle_change(&st, now);
				next++;
			}
		}
		else if (now - 1000 <= stream_end && 0 == (now - 1000) % period)
			zbx_lld_settle_change(&st, now);

		if (SUCCEED == zbx_lld_settle_due(&st, now, N, M) && num < at_max)
			at[num++] = now - 1000;
	}

	return num;
}

int	main(void)
{
	int	at[100], num;
	int	none[] = {-1}, burst[] = {0, 1, 1, 5, -1}, two[] = {0, 100, -1};

	num = play(none, 0, 0, 1000, at, 100);
	CHECK(0 == num, "no change, no request");

	num = play(burst, 0, 0, 1000, at, 100);
	CHECK(1 == num && 5 + N == at[0], "a burst of changes: one request, N after the last one");

	num = play(two, 0, 0, 1000, at, 100);
	CHECK(2 == num && N == at[0] && 100 + N == at[1], "changes further apart than N: a request for each");

	/* a change every 10 s for 15 minutes: never quiet for N, a request M after the first change that no request covers */
	num = play(NULL, 10, 900, 1500, at, 100);
	CHECK(3 == num && M == at[0] && 2 * M + 10 == at[1] && 3 * M + 20 == at[2], "a stream of changes: a request every M after the first change that no request covers");

	/* a change every 60 s: quiet for N after each one, so M is never reached */
	num = play(NULL, 60, 900, 1500, at, 100);
	CHECK(16 == num && N == at[0] && 60 + N == at[1], "a change every minute: a request N after each one");

	/* the reason of a request (server/037 part 4, D133 item 3) */
	{
		zbx_lld_settle_t	st = {100, 150};

		CHECK(0 == strcmp("quiet time", zbx_lld_settle_reason(&st, 150 + N, M)), "the reason is the quiet time before the cap");
		CHECK(0 == strcmp("cap", zbx_lld_settle_reason(&st, 100 + M, M)), "the reason is the cap when the first change is M old");
		st.first = 0;
		CHECK(0 == strcmp("quiet time", zbx_lld_settle_reason(&st, 5000, M)), "no change waits: not the cap");
	}

	printf("%d failures\n", failures);

	return 0 == failures ? 0 : 1;
}
