/* One cycle of the topology housekeeping (zbx_topology_housekeeping, server/056 part 2, model 8.10) against the lab database, driven by test_topology_housekeeper_db.py.
 * argv: database user, socket; the password is in TARGETS_DB_PASSWORD. Environment: HK_NOW, HK_PERIOD (seconds), HK_BATCH; HK_BREAK_FENCE=1 changes topo_run_mark.owner before the
 * first batch (a run took the fence over); HK_FAIL_SELECT=1 makes the selects of the rules fail from the first batch on. Prints key=value lines of the result.
 */
#include "topology_housekeeper.h"

#include "zbxcommon.h"
#include "zbxdb.h"
#include "zbxnum.h"
#include "zbxstr.h"

static void	break_fence(void *data, const char *rule)
{
	ZBX_UNUSED(data);
	ZBX_UNUSED(rule);

	zbx_db_execute("update topo_run_mark set owner='taken-by-a-run' where id=1");
}

static int	batches = 0;

/* no select that examines more than one row is allowed any more: it fails, the updates of a row by its id do not */
static void	fail_selects(void *data, const char *rule)
{
	ZBX_UNUSED(data);
	ZBX_UNUSED(rule);
	batches++;

	zbx_db_execute("set session max_join_size=1,sql_big_selects=0");
}

static int	env_int(const char *name, int def)
{
	int	v;

	if (NULL == getenv(name) || SUCCEED != zbx_is_int(getenv(name), &v))
		return def;

	return v;
}

int	main(int argc, char **argv)
{
	zbx_db_config_t			*config;
	zbx_topology_hk_result_t	r;
	zbx_topology_hk_hooks_t		hooks = {break_fence, NULL}, failing = {fail_selects, NULL};
	char				*error = NULL;

	if (3 > argc)
		return 2;

	config = zbx_db_config_create();
	config->dbname = zbx_strdup(NULL, "zabbix");	/* the lab database, no other */
	config->dbuser = zbx_strdup(NULL, argv[1]);
	config->dbsocket = zbx_strdup(NULL, argv[2]);
	config->dbhost = zbx_strdup(NULL, "localhost");

	if (NULL != getenv("TARGETS_DB_PASSWORD"))
		config->dbpassword = zbx_strdup(NULL, getenv("TARGETS_DB_PASSWORD"));

	zbx_init_library_db(config);

	if (SUCCEED != zbx_db_library_init(&error) || SUCCEED != zbx_db_init(&error))
	{
		fprintf(stderr, "cannot initialize the database: %s\n", ZBX_NULL2EMPTY_STR(error));
		return 1;
	}

	zbx_db_connect(ZBX_DB_CONNECT_NORMAL);
	zbx_topology_housekeeping(env_int("HK_NOW", 0), env_int("HK_PERIOD", 0), env_int("HK_BATCH", 0),
			NULL != getenv("HK_BREAK_FENCE") ? &hooks : NULL != getenv("HK_FAIL_SELECT") ? &failing : NULL, &r);
	zbx_db_close();

	printf("skipped=%d\ndevices=%d\nports=%d\nlinks=%d\nlinks_superseded=%d\nports_orphan=%d\nobservations=%d\nfence_lost=%d\nfailed=%d\nbatches=%d\n", r.skipped,
			r.devices, r.ports, r.links, r.links_superseded, r.ports_orphan, r.observations, r.fence_lost, r.failed,
			batches);

	return 0;
}
