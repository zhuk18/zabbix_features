/* The bridge path of a RouterOS port id (server/050 part 1, model 2.190 §6.7.2, D141): zbx_topology_farport_classify_candidates() of topology_farport.c on fixture rows of the lab database.
 * Built and run by test_bridge_path.py, which writes and removes the fixture rows. argv: database user, socket, the candidates as a JSON array, the map of the run (Device id => names of its ifType-209 Ports; 2.192); the password is in TARGETS_DB_PASSWORD.
 * Prints the candidates after the classification as JSON. */
#include "../../../../../src/zabbix_server/topology/topology_farport.c"

#include "zbxdb.h"
#include "zbxdbhigh.h"

int	main(int argc, char **argv)
{
	zbx_db_config_t		*config;
	zbx_dbconn_t		*db;
	zbx_topology_run_t	run;
	zbx_jv_t		*candidates;
	char			*error = NULL, *text;
	int			ret;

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

	db = zbx_dbconn_create();

	if (ZBX_DB_OK != zbx_dbconn_open(db))
		return 1;

	if (NULL == (candidates = zbx_jv_parse(argv[3])))
		return 2;

	zbx_topology_run_init(&run, db, (int)time(NULL), NULL, NULL);
	if (4 < argc)
		run.bridge_ports = zbx_jv_parse(argv[4]);	/* what the run builds after pass A from the PORTS rows */
	ret = zbx_topology_farport_classify_candidates(&run, candidates);
	text = zbx_jv_dump(candidates);
	printf("classify %s\n%s\n", SUCCEED == ret ? "ok" : "FAILED", text);
	zbx_free(text);

	zbx_topology_run_clear(&run);
	zbx_dbconn_close(db);
	zbx_dbconn_free(db);

	return SUCCEED == ret ? 0 : 1;
}
