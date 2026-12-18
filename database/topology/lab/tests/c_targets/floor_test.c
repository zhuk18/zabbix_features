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
	printf("%d failures\n", failures);

	return 0 == failures ? 0 : 1;
}
