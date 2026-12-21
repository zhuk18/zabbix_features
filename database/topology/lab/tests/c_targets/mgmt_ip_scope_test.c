/* A Device made from a claim has the scope only with a value of mgmt_ip (server/054, model 2.194, D149): zbx_topology_identify_device() of topology_identify.c with force_new on fixture data of the lab
 * database. Built and run by test_mgmt_ip_scope.py, which removes what it made. argv: database user, socket, the incoming claim as JSON. Prints the id of the new Device and its attrs.
 * The password is in TARGETS_DB_PASSWORD. */
#include "../../../../../src/zabbix_server/topology/topology_identify.c"

#include "zbxdb.h"
#include "zbxdbhigh.h"

int	main(int argc, char **argv)
{
	zbx_db_config_t		*config;
	zbx_dbconn_t		*db;
	zbx_topology_run_t	run;
	char			*error = NULL;
	int			ret;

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

	db = zbx_dbconn_create();

	if (ZBX_DB_OK != zbx_dbconn_open(db))
		return 1;

	zbx_topology_run_init(&run, db, (int)time(NULL), NULL, NULL);
	{
		zbx_jv_t	*incoming = zbx_jv_parse(argv[3]), *attrs;
		int		failed = 0;
		zbx_uint64_t	id;
		char		*text;

		if (NULL == incoming)
			return 2;

		id = zbx_topology_identify_device(&run, incoming, 0, (int)time(NULL), 0, NULL, 1, NULL, &failed);
		attrs = 0 != id ? zbx_topology_store_node_attrs(&run, id) : zbx_jv_obj();
		text = zbx_jv_dump(attrs);
		printf("identify %s %llu\n%s\n", 0 == failed ? "ok" : "FAILED", (unsigned long long)id, text);
		zbx_free(text);
		ret = 0 == failed ? SUCCEED : FAIL;
	}

	zbx_topology_run_clear(&run);
	zbx_dbconn_close(db);
	zbx_dbconn_free(db);

	return SUCCEED == ret ? 0 : 1;
}
