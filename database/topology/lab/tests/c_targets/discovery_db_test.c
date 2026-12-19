/* The discovery manager's end of a cycle and the operation "Add host" against the database (server/034). Built and run by test_discovery_no_host.py, which writes the fixture rows.
 * argv: database user, socket, then
 *   events <druleid> <dcheckid> <probed ip> <discoverer|server>   probes one address and ends the cycle; prints "event <dhostid>" for every host status event
 *   addhost <dhostid> <groupid>                                   the operation "Add host" for the event of a discovered host; prints "hostid <id>"
 * The password is in TARGETS_DB_PASSWORD.
 */
#include "../../../../../src/zabbix_server/discovery/discovery_server.h"
#include "../../../../../src/zabbix_server/operations/operations.h"

#include "zbxcommon.h"
#include "zbxcacheconfig.h"
#include "zbxdb.h"
#include "zbxstr.h"
#include "zbxtime.h"
#include "zbx_discoverer_constants.h"
#include "zbx_host_constants.h"

/* the configuration cache is not there: the data source is the server, no proxy group */
zbx_uint64_t	__wrap_zbx_dc_get_proxy_groupid(zbx_uint64_t proxyid);
zbx_uint64_t	__wrap_zbx_dc_get_proxy_groupid(zbx_uint64_t proxyid)
{
	ZBX_UNUSED(proxyid);

	return 0;
}

static void	add_event_cb(zbx_db_event *event)
{
	if (EVENT_OBJECT_DHOST == event->object)
		printf("event " ZBX_FS_UI64 "\n", event->objectid);
}

int	main(int argc, char **argv)
{
	zbx_db_config_t	*config;
	char		*error = NULL;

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

	zbx_db_connect(ZBX_DB_CONNECT_NORMAL);

	if (0 == strcmp(argv[3], "events") && 8 == argc)
	{
		zbx_uint64_t		druleid = strtoull(argv[4], NULL, 10), dcheckid = strtoull(argv[5], NULL, 10);
		zbx_vector_uint64_t	dserviceids;
		zbx_db_dhost		dhost = {0};
		int			discoverer = 0 == strcmp(argv[7], "discoverer");

		zbx_vector_uint64_create(&dserviceids);

		zbx_db_begin();

		if (0 != discoverer)
		{
			zbx_discovery_update_service_discoverer(NULL, druleid, dcheckid, 0, &dhost, argv[6], "", 161,
					DOBJECT_STATUS_UP, "", time(NULL), &dserviceids, add_event_cb);
			zbx_discovery_update_hosts_discoverer(druleid, time(NULL), add_event_cb);
		}
		else
		{
			zbx_discovery_update_service_server(NULL, druleid, dcheckid, 0, &dhost, argv[6], "", 161,
					DOBJECT_STATUS_UP, "", time(NULL), &dserviceids, add_event_cb);
			zbx_discovery_update_hosts_server(druleid, time(NULL), add_event_cb);
		}

		zbx_db_commit();
		zbx_vector_uint64_destroy(&dserviceids);
	}
	else if (0 == strcmp(argv[3], "addhost") && 6 == argc)
	{
		zbx_db_event	event = {0};
		zbx_config_t	cfg = {0};
		zbx_op_host_t	h = {0};

		event.source = EVENT_SOURCE_DISCOVERY;
		event.object = EVENT_OBJECT_DHOST;
		event.objectid = strtoull(argv[4], NULL, 10);
		event.eventid = 1;
		cfg.discovery_groupid = strtoull(argv[5], NULL, 10);
		cfg.default_inventory_mode = HOST_INVENTORY_DISABLED;

		zbx_db_begin();
		op_host_add(&event, &cfg, &h);
		zbx_db_commit();

		printf("hostid " ZBX_FS_UI64 "\n", h.hostid);
	}
	else
		return 2;

	zbx_db_close();

	return 0;
}
