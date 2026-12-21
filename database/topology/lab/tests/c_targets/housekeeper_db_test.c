/* One cycle of the topology housekeeping (zbx_topology_housekeeping, server/056 part 2, model 8.10) against the lab database, driven by test_topology_housekeeper_db.py.
 * argv: database user, socket; the password is in TARGETS_DB_PASSWORD. Environment: HK_NOW, HK_PERIOD (seconds), HK_BATCH; HK_BREAK_FENCE=1 changes topo_run_mark.owner before the
 * first batch (a run took the fence over). Prints key=value lines of the result.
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
	zbx_topology_hk_hooks_t		hooks = {break_fence, NULL};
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
			NULL != getenv("HK_BREAK_FENCE") ? &hooks : NULL, &r);
	zbx_db_close();

	printf("skipped=%d\ndevices=%d\nports=%d\nlinks=%d\nlinks_superseded=%d\nports_orphan=%d\nobservations=%d\nfence_lost=%d\n", r.skipped,
			r.devices, r.ports, r.links, r.links_superseded, r.ports_orphan, r.observations, r.fence_lost);

	return 0;
}
