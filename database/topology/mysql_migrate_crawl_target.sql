-- topology-1-model.md §6.12 (2.195, D150, task 055): the targets of the crawl "Discover network". Idempotent. Apply to a `zabbix` database that has the topology tables:
--   mysql -uzabbix zabbix < database/topology/mysql_migrate_crawl_target.sql
-- topo_crawl_target: one row per discovery rule in topology mode and Device, replaced for a rule by the run manager after each run (zbx_topology_targets_record). Not a history: only the last run.
-- reason: target | has_host | no_host | duplicate | no_address | not_routable | outside | in_use | other; address = the address that was looked at (NULL: the Device has none); clock = the run.
CREATE TABLE IF NOT EXISTS topo_crawl_target (
	druleid BIGINT UNSIGNED NOT NULL,
	deviceid BIGINT UNSIGNED NOT NULL,
	address VARCHAR(255) NULL,
	reason VARCHAR(16) NOT NULL,
	clock INT UNSIGNED NOT NULL,
	PRIMARY KEY (druleid, deviceid),
	KEY topo_crawl_target_1 (deviceid),
	KEY topo_crawl_target_2 (druleid, reason),
	CONSTRAINT topo_crawl_target_1 FOREIGN KEY (druleid) REFERENCES drules (druleid) ON DELETE CASCADE,
	CONSTRAINT topo_crawl_target_2 FOREIGN KEY (deviceid) REFERENCES topo_nodes (id) ON DELETE CASCADE
) ENGINE=InnoDB;
