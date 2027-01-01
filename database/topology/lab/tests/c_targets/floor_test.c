/* The floor between `data` runs (zbx_topology_data_run_wait in src/zabbix_server/lld/lld_settle.h, server/035). Built and run by test_lld_settle.py. */
#include "lld_settle.h"

#include "zbxcommon.h"

static int	failures = 0;

#define CHECK(condition, text)	do { if (!(condition)) { printf("FAIL: %s\n", text); failures++; } } while (0)

int	main(void)
{
	CHECK(50 == zbx_topology_data_run_wait("data", 1000, 1010), "a data request 10 s after a run waits 50 s more");
	CHECK(1 == zbx_topology_data_run_wait("data", 1000, 1059), "at 59 s it waits 1 s");
	CHECK(0 == zbx_topology_data_run_wait("data", 1000, 1060), "at 60 s it is taken");
	CHECK(0 == zbx_topology_data_run_wait("data", 1000, 5000), "long after a run it is taken");
	CHECK(0 == zbx_topology_data_run_wait("user", 1000, 1010), "a user request is not delayed");
	CHECK(0 == zbx_topology_data_run_wait("timer", 1000, 1010), "a timer request is not delayed");
	CHECK(0 == zbx_topology_data_run_wait("data", 0, 1010), "no run has ended (or one is running): not delayed by the floor");
	/* a stream of data requests every second after a run that ended at 1000: taken first at 1060 */
	{
		int	first = 0;

		for (int now = 1001; now < 1200 && 0 == first; now++)
			if (0 == zbx_topology_data_run_wait("data", 1000, now))
				first = now;
		CHECK(1060 == first, "the first data run is 60 s after the end of the last one");
	}
	/* the loop of the topology processor (server/036): a run ended at 1000, a data request waits from 1005; the poll is every 10 s from 1003; with the wake at the end of the floor the request is taken at 1060, */
	/* without it at the first poll after that */
	for (int wake = 0; wake <= 1; wake++)
	{
		int	last_poll = 1003, wake_at = 0, taken = 0;

		for (int now = 1004; now < 1200 && 0 == taken; now++)
		{
			if (SUCCEED != zbx_topology_processor_poll_due(now, last_poll, 10, wake_at))
				continue;

			last_poll = now;
			wake_at = 0;

			if (now < 1005)
				continue;

			if (0 == zbx_topology_data_run_wait("data", 1000, now))
				taken = now;
			else if (0 != wake)
				wake_at = now + zbx_topology_data_run_wait("data", 1000, now);
		}

		if (0 != wake)
			CHECK(taken >= 1060 && taken <= 1061, "with the wake a data request 10 s after a run is taken at 60 s (1 s allowed)");
		else
			CHECK(1063 == taken, "without the wake the first poll after the floor takes it (1063 here)");
	}
	printf("%d failures\n", failures);

	return 0 == failures ? 0 : 1;
}
