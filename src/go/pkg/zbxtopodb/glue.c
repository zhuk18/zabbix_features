/* server/004 part 1: the C layer of Zabbix server for the topology process (configuration, Vault, database). */
#include "config.h"
#include "zbxcommon.h"
#include "zbxcfg.h"
#include "zbxdb.h"
#include "zbxdbhigh.h"
#include "zbxvault.h"
#include "zbxlog.h"
#include "zbxstr.h"
#include "glue.h"

static zbx_db_config_t		*dbc;
static zbx_config_vault_t	vault;
static char			*source_ip, *ssl_ca, *ssl_cert, *ssl_key;
static zbx_dbconn_t		*db;

static const char	*topo_progname(void)
{
	return "zabbix_topology";
}

/* the topology process reads only these parameters; every other parameter of zabbix_server.conf is ignored (ZBX_CFG_NOT_STRICT) */
int	topo_load_config(const char *file, char **error)
{
	dbc = zbx_db_config_create();
	memset(&vault, 0, sizeof(vault));

	zbx_cfg_line_t	cfg[] =
	{
		{"DBHost",		&(dbc->dbhost),			ZBX_CFG_TYPE_STRING_LIST,	ZBX_CONF_PARM_OPT,	0,	0},
		{"DBName",		&(dbc->dbname),			ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_MAND,	0,	0},
		{"DBSchema",		&(dbc->dbschema),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"DBUser",		&(dbc->dbuser),			ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"DBPassword",		&(dbc->dbpassword),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"DBSocket",		&(dbc->dbsocket),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"DBPort",		&(dbc->dbport),			ZBX_CFG_TYPE_INT,		ZBX_CONF_PARM_OPT,	1024,	65535},
		{"DBTLSConnect",	&(dbc->db_tls_connect),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"DBTLSCertFile",	&(dbc->db_tls_cert_file),	ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"DBTLSKeyFile",	&(dbc->db_tls_key_file),	ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"DBTLSCAFile",		&(dbc->db_tls_ca_file),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"DBTLSCipher",		&(dbc->db_tls_cipher),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"DBTLSCipher13",	&(dbc->db_tls_cipher_13),	ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"VaultToken",		&(vault.token),			ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"Vault",		&(vault.name),			ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"VaultTLSCertFile",	&(vault.tls_cert_file),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"VaultTLSKeyFile",	&(vault.tls_key_file),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"VaultURL",		&(vault.url),			ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"VaultPrefix",		&(vault.prefix),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"VaultDBPath",		&(vault.db_path),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"VaultAppRoleID",	&(vault.app_role_id),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"VaultAppSecretID",	&(vault.app_secret_id),		ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"SourceIP",		&source_ip,			ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"SSLCALocation",	&ssl_ca,			ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"SSLCertLocation",	&ssl_cert,			ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{"SSLKeyLocation",	&ssl_key,			ZBX_CFG_TYPE_STRING,		ZBX_CONF_PARM_OPT,	0,	0},
		{0}
	};

	zbx_init_library_common(zabbix_log_impl, zbx_get_log_level_impl, topo_progname, NULL);
	zbx_init_library_cfg(ZBX_PROGRAM_TYPE_SERVER, file);

	if (SUCCEED != zbx_parse_cfg_file(file, cfg, ZBX_CFG_FILE_REQUIRED, ZBX_CFG_NOT_STRICT, ZBX_CFG_NO_EXIT_FAILURE,
			ZBX_CFG_ENVVAR_USE))
	{
		*error = zbx_strdup(NULL, "cannot parse the configuration file");
		return FAIL;
	}

	/* the defaults that zbx_set_defaults() of server.c sets and that the libraries expect (a static function of the server, not in a library) */
	if (NULL == vault.url)
		vault.url = zbx_strdup(NULL, ZBX_VAULT_DEFAULT_URL);

	return SUCCEED;
}

int	topo_credentials(char **error)
{
	if (SUCCEED != zbx_vault_token_from_env_get(&vault.token, error))
		return FAIL;

	if (SUCCEED != zbx_vault_is_configured(&vault))
		return SUCCEED;		/* no Vault: DBUser and DBPassword of the file */

	if (SUCCEED != zbx_vault_validate_config(&vault, dbc->dbuser, dbc->dbpassword, error))
		return FAIL;

	zbx_vault_init(vault.name);

	return zbx_vault_db_credentials_get(&vault, &dbc->dbuser, &dbc->dbpassword, source_ip, ssl_ca, ssl_cert, ssl_key,
			error);
}

int	topo_vault_configured(void)
{
	return SUCCEED == zbx_vault_is_configured(&vault) ? 1 : 0;
}

int	topo_connect(char **error)
{
	zbx_init_library_db(dbc);

	if (SUCCEED != zbx_db_library_init(error))
		return FAIL;

	if (NULL == (db = zbx_dbconn_create_custom(dbc)))
	{
		*error = zbx_strdup(NULL, "cannot create the database connection");
		return FAIL;
	}

	zbx_dbconn_set_connect_options(db, ZBX_DB_CONNECT_ONCE);

	if (ZBX_DB_OK != zbx_dbconn_open(db))
	{
		*error = zbx_strdup(NULL, "cannot connect to the database");
		return FAIL;
	}

	return SUCCEED;
}

/* one row of the run row as text: status|requested_at|heartbeat|executor_seen_at (NULL when there is no row) */
char	*topo_select_run_row(void)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	char		*out = NULL;

	if (NULL == (result = zbx_dbconn_select(db, "select status,requested_at,heartbeat,executor_seen_at from topo_run where id=1")))
		return NULL;

	if (NULL != (row = zbx_db_fetch(result)))
		out = zbx_dsprintf(NULL, "%s|%s|%s|%s", row[0], row[1], row[2], row[3]);

	zbx_db_free_result(result);

	return out;
}

void	topo_close(void)
{
	if (NULL != db)
	{
		zbx_dbconn_close(db);
		zbx_dbconn_free(db);
		db = NULL;
	}
}

const char	*topo_cfg_dbname(void)
{
	return dbc->dbname;
}

const char	*topo_cfg_dbuser(void)
{
	return dbc->dbuser;
}

void	topo_free(void *p)
{
	zbx_free(p);
}

/* ---- the narrow interface of the topology process over the server's database layer: one connection object per caller ---- */

void	*topo_conn_open(int reconnect, char **error)
{
	zbx_dbconn_t	*c;

	if (NULL == (c = zbx_dbconn_create_custom(dbc)))
	{
		*error = zbx_strdup(NULL, "cannot create the database connection");
		return NULL;
	}

	/* NORMAL: the layer reconnects and repeats a statement while the database is down (as the server's processes); ONCE: it gives the error back */
	zbx_dbconn_set_connect_options(c, 0 != reconnect ? ZBX_DB_CONNECT_NORMAL : ZBX_DB_CONNECT_ONCE);

	if (ZBX_DB_OK != zbx_dbconn_open(c))
	{
		zbx_dbconn_free(c);
		*error = zbx_strdup(NULL, "cannot connect to the database");
		return NULL;
	}

	return c;
}

void	topo_conn_close(void *c)
{
	zbx_dbconn_close((zbx_dbconn_t *)c);
	zbx_dbconn_free((zbx_dbconn_t *)c);
}

/* the number of rows changed, or ZBX_DB_FAIL / ZBX_DB_DOWN (negative) */
int	topo_conn_exec(void *c, const char *sql)
{
	return zbx_dbconn_execute((zbx_dbconn_t *)c, "%s", sql);
}

void	*topo_conn_select(void *c, const char *sql)
{
	return zbx_dbconn_select((zbx_dbconn_t *)c, "%s", sql);
}

char	**topo_result_fetch(void *r)
{
	return zbx_db_fetch((zbx_db_result_t)r);
}

void	topo_result_free(void *r)
{
	zbx_db_free_result((zbx_db_result_t)r);
}

char	*topo_row_field(char **row, int i)
{
	return row[i];
}

int	topo_conn_begin(void *c)
{
	return zbx_dbconn_begin((zbx_dbconn_t *)c);
}

int	topo_conn_commit(void *c)
{
	return zbx_dbconn_commit((zbx_dbconn_t *)c);
}

int	topo_conn_rollback(void *c)
{
	return zbx_dbconn_rollback((zbx_dbconn_t *)c);
}

char	*topo_conn_escape(void *c, const char *s)
{
	return zbx_dbconn_dyn_escape_string((zbx_dbconn_t *)c, s);
}

int	topo_db_type(void)
{
#if defined(HAVE_POSTGRESQL)
	return 2;
#else
	return 1;
#endif
}
