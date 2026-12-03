int	topo_load_config(const char *file, char **error);
int	topo_credentials(char **error);
int	topo_vault_configured(void);
int	topo_connect(char **error);
char	*topo_select_run_row(void);
void	topo_close(void);
const char	*topo_cfg_dbname(void);
const char	*topo_cfg_dbuser(void);
void	topo_free(void *p);
