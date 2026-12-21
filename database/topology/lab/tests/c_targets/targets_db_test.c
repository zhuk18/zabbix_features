/* The read of the targets of a topology-mode discovery rule from the database (zbx_topology_targets_read, server/029, D114 item 7). Built and run by test_topology_targets_db.py,
 * which writes the fixture rows. argv: database user, socket, allowed subnets (ranges); the password is in TARGETS_DB_PASSWORD. Prints one target per line.
 */
#include "topology_targets.h"

#include "zbxcommon.h"
#include "zbxdb.h"
#include "zbxnum.h"
#include "zbxstr.h"

int	main(int argc, char **argv)
{
	zbx_db_config_t		*config;
	zbx_iprange_t		allowed[8];
	zbx_vector_str_t	targets;
	char			*error = NULL;
	int			allowed_num = 0;

	if (4 > argc)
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

	for (int i = 3; i < argc && allowed_num < 8; i++)
	{
		if (SUCCEED == zbx_iprange_parse(&allowed[allowed_num], argv[i]))
			allowed_num++;
	}

	zbx_db_connect(ZBX_DB_CONNECT_NORMAL);
	zbx_vector_str_create(&targets);
	zbx_topology_targets_read(allowed, allowed_num, &targets);

	/* server/055: TARGETS_RECORD_DRULE=<druleid> also writes topo_crawl_target of the rule (zbx_topology_targets_record) */
	if (NULL != getenv("TARGETS_RECORD_DRULE"))
	{
		zbx_uint64_t	druleid = 0;

		if (SUCCEED == zbx_is_uint64(getenv("TARGETS_RECORD_DRULE"), &druleid))
			zbx_topology_targets_record(druleid, allowed, allowed_num);
	}

	zbx_db_close();

	for (int i = 0; i < targets.values_num; i++)
		printf("%s\n", targets.values[i]);

	return 0;
}
