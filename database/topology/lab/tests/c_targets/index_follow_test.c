/* A port follows its name (server/052 part 2, model 2.65 §6.6, D144 item 2): follow_names() of topology_ports.c on a Device of the lab database made by test_port_follows_name.py (nothing is committed).
 * argv: database user, socket, the Device id, the rows of one PORTS snapshot as a JSON array, the ids of the Ports to print; the password is in TARGETS_DB_PASSWORD.
 * Prints the result of the step and the attrs of the Ports. */
#include "../../../../../src/zabbix_server/topology/topology_ports.c"

#include "zbxdb.h"
#include "zbxdbhigh.h"

int	main(int argc, char **argv)
{
	zbx_db_config_t		*config;
	zbx_dbconn_t		*db;
	zbx_topology_run_t	run;
	char			*error = NULL, *text;
	int			ret;

	if (6 > argc)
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

	{
		port_snapshot_t	snapshot;
		zbx_vector_ptr_t	snapshots;
		zbx_jv_t		*rows;
		char			*text, *list = zbx_strdup(NULL, argv[5]), *token, *save = NULL;

		if (NULL == (rows = zbx_jv_parse(argv[4])))
			return 2;

		zbx_vector_ptr_create(&snapshot.rows);
		zbx_vector_ptr_create(&snapshots);
		for (int i = 0; i < zbx_jv_len(rows); i++)
			zbx_vector_ptr_append(&snapshot.rows, zbx_jv_val_at(rows, i));
		zbx_vector_ptr_append(&snapshots, &snapshot);

		zbx_topology_run_init(&run, db, (int)time(NULL), NULL, NULL);
		ret = follow_names(&run, (zbx_uint64_t)strtoull(argv[3], NULL, 10), &snapshots);
		printf("follow %s\nsummary %d %d\n", SUCCEED == ret ? "ok" : "FAILED",
				(int)zbx_jv_as_int(zbx_jv_get(run.summary, "ports_index_followed"), -1),
				(int)zbx_jv_as_int(zbx_jv_get(run.summary, "ports_index_dropped"), -1));
		for (token = strtok_r(list, ",", &save); NULL != token; token = strtok_r(NULL, ",", &save))
		{
			zbx_jv_t	*attrs = zbx_topology_store_node_attrs(&run, (zbx_uint64_t)strtoull(token, NULL, 10));

			text = zbx_jv_dump(attrs);
			printf("port %s %s\n", token, text);
			zbx_free(text);
		}
	}
	zbx_topology_run_clear(&run);
	zbx_dbconn_close(db);
	zbx_dbconn_free(db);

	return SUCCEED == ret ? 0 : 1;
}
