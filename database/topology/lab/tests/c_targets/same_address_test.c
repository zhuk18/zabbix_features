/* same_address of the duplicate candidates (model 6.7.5, 2.187 D138; server/043 part 2): the section of zbx_topology_close_run that marks Devices with one address in one scope,
 * run on fixture rows of the lab database. Built and run by test_same_address.py, which writes and removes the fixture rows (high ids, its own marker in attrs).
 * The file includes topology_close.c to reach the static close_duplicates(). argv: database user, socket. The password is in TARGETS_DB_PASSWORD. */
#include "../../../../../src/zabbix_server/topology/topology_close.c"

#include "zbxdb.h"
#include "zbxdbhigh.h"

int	main(int argc, char **argv)
{
	zbx_db_config_t		*config;
	zbx_dbconn_t		*db;
	zbx_topology_run_t	run;
	zbx_vector_ptr_t	identified;
	zbx_int64_t		after = 0, added = 0;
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

	zbx_vector_ptr_create(&identified);
	zbx_topology_run_init(&run, db, (int)time(NULL), NULL, NULL);
	{
		zbx_jv_t	*dc = zbx_jv_set(run.summary, "duplicate_candidates", zbx_jv_obj());	/* as zbx_topology_close_run does before the section */

		zbx_jv_set(dc, "count", zbx_jv_int(0));
		zbx_jv_set(dc, "pairs", zbx_jv_int(0));
		zbx_jv_set(dc, "new", zbx_jv_int(0));
	}
	ret = close_duplicates(&run, &identified, &after, &added);
	printf("close_duplicates %s pairs %lld new %lld\n", SUCCEED == ret ? "ok" : "FAILED", (long long)after, (long long)added);

	zbx_topology_run_clear(&run);
	zbx_vector_ptr_destroy(&identified);
	zbx_dbconn_close(db);
	zbx_dbconn_free(db);

	return SUCCEED == ret ? 0 : 1;
}
