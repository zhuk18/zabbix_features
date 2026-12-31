-- One-time script for the lab database, task 264 Parts A-C (D240). Not a patch: patches 8010015-8010020 are changed in the code, and dbversion stays.
-- Stop Zabbix server first and take a dump. Run once:  mysql -uzabbix zabbix < 264-links.sql
-- Copies the links of topo_edges to topo_link (the same ids) and their acknowledgments to topo_link_ack, renames topo_link_state.edge_id to linkid and drops claim_row_id and topo_edges.
-- A discovered link with `superseded_at` is history that code before task 263 wrote; nothing reads it, so it is not copied.
-- The script stops at its first error; topo_edges is dropped by the last statements only. The first statements check that no two of the links share a near or a far port:
-- when they do, the script stops before it changes anything.

CREATE TEMPORARY TABLE copied_links (id bigint unsigned NOT NULL PRIMARY KEY, src bigint unsigned NOT NULL UNIQUE, dst bigint unsigned NULL UNIQUE);
INSERT INTO copied_links (id, src, dst)
	SELECT id, src_id, IF(type = 'physical_link', dst_id, NULL)
	FROM topo_edges
	WHERE type IN ('physical_link', 'device_link')
		AND NOT (JSON_EXTRACT(attrs, '$.superseded_at') IS NOT NULL AND COALESCE(JSON_UNQUOTE(JSON_EXTRACT(attrs, '$.discovered_via')), '') <> 'manual');

CREATE TABLE `topo_link` (
	`topo_linkid`            bigint unsigned                           NOT NULL,
	`src_portid`             bigint unsigned                           NOT NULL,
	`dst_deviceid`           bigint unsigned                           NOT NULL,
	`dst_portid`             bigint unsigned                           NULL,
	`discovered_via`         varchar(16)     DEFAULT ''                NOT NULL,
	`last_seen`              integer         DEFAULT '0'               NOT NULL,
	`faded`                  integer         DEFAULT '0'               NOT NULL,
	`far_port_reason`        integer         DEFAULT '0'               NOT NULL,
	`far_port`               varchar(255)    DEFAULT ''                NOT NULL,
	`far_port_descr`         varchar(255)    DEFAULT ''                NOT NULL,
	`far_port_type`          varchar(32)     DEFAULT ''                NOT NULL,
	`lldp_port`              varchar(255)    DEFAULT ''                NOT NULL,
	`cdp_port`               varchar(255)    DEFAULT ''                NOT NULL,
	`accepted_at`            integer         DEFAULT '0'               NOT NULL,
	`accepted_by`            bigint unsigned                           NULL,
	`created_at`             integer         DEFAULT '0'               NOT NULL,
	`updated_at`             integer         DEFAULT '0'               NOT NULL,
	`created_by`             bigint unsigned                           NULL,
	`updated_by`             bigint unsigned                           NULL,
	PRIMARY KEY (topo_linkid)
) ENGINE=InnoDB;
CREATE UNIQUE INDEX `topo_link_1` ON `topo_link` (`src_portid`);
CREATE UNIQUE INDEX `topo_link_2` ON `topo_link` (`dst_portid`);
CREATE INDEX `topo_link_3` ON `topo_link` (`dst_deviceid`);
CREATE TABLE `topo_link_ack` (
	`topo_linkid`            bigint unsigned                           NOT NULL,
	`topo_deviceid`          bigint unsigned                           NOT NULL,
	`remote_key`             varchar(300)    DEFAULT ''                NOT NULL,
	`clock`                  integer         DEFAULT '0'               NOT NULL,
	`userid`                 bigint unsigned                           NULL,
	PRIMARY KEY (topo_linkid,topo_deviceid)
) ENGINE=InnoDB;
CREATE INDEX `topo_link_ack_1` ON `topo_link_ack` (`topo_deviceid`);
ALTER TABLE `topo_link` ADD CONSTRAINT `c_topo_link_1` FOREIGN KEY (`src_portid`) REFERENCES `topo_nodes` (`id`) ON DELETE CASCADE;
ALTER TABLE `topo_link` ADD CONSTRAINT `c_topo_link_2` FOREIGN KEY (`dst_deviceid`) REFERENCES `topo_nodes` (`id`) ON DELETE CASCADE;
ALTER TABLE `topo_link` ADD CONSTRAINT `c_topo_link_3` FOREIGN KEY (`dst_portid`) REFERENCES `topo_nodes` (`id`) ON DELETE CASCADE;
ALTER TABLE `topo_link_ack` ADD CONSTRAINT `c_topo_link_ack_1` FOREIGN KEY (`topo_linkid`) REFERENCES `topo_link` (`topo_linkid`) ON DELETE CASCADE;
ALTER TABLE `topo_link_ack` ADD CONSTRAINT `c_topo_link_ack_2` FOREIGN KEY (`topo_deviceid`) REFERENCES `topo_nodes` (`id`) ON DELETE CASCADE;

INSERT INTO topo_link (topo_linkid, src_portid, dst_deviceid, dst_portid, discovered_via, last_seen, faded, far_port_reason, far_port, far_port_descr, far_port_type, lldp_port, cdp_port,
		accepted_at, accepted_by, created_at, updated_at, created_by, updated_by)
	SELECT e.id, e.src_id, IF(e.type = 'device_link', e.dst_id, p.device_id), IF(e.type = 'device_link', NULL, e.dst_id),
		LEFT(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.discovered_via')), ''), 16), COALESCE(JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.last_seen')), 0), IF(JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.faded')) IN ('true', '1'), 1, 0),
		IF(e.type = 'device_link', FIELD(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.far_port_reason')), ''), 'port_unmatched', 'port_shared_id', 'lag_ambiguous', 'lldp_cdp_ports_differ', 'manual', 'fdb_mac_only', 'port_not_advertised', 'several_far_ports'), 0),
		LEFT(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.far_port_hint.rem_port')), ''), 255), LEFT(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.far_port_hint.rem_port_desc')), ''), 255), LEFT(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.far_port_hint.rem_port_type')), ''), 32),
		LEFT(COALESCE(IF(e.type = 'device_link', JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.far_port_hint.lldp')), JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.ports_differ.lldp'))), ''), 255), LEFT(COALESCE(IF(e.type = 'device_link', JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.far_port_hint.cdp')), JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.ports_differ.cdp'))), ''), 255),
		COALESCE(JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.accepted_at')), 0), a.userid, COALESCE(JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.created_at')), e.created_at), COALESCE(JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.created_at')), e.created_at), c.userid, c.userid
	FROM topo_edges e
		LEFT JOIN topo_nodes p ON p.id = e.dst_id AND e.type = 'physical_link'
		LEFT JOIN users a ON a.username = JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.accepted_by'))
		LEFT JOIN users c ON c.userid = JSON_UNQUOTE(JSON_EXTRACT(e.attrs, '$.created_by'))
	WHERE e.id IN (SELECT id FROM copied_links)
	ORDER BY e.id;

INSERT IGNORE INTO topo_link_ack (topo_linkid, topo_deviceid, remote_key, clock, userid)
	SELECT e.id, k.device_id, LEFT(COALESCE(k.remote_key, ''), 300), COALESCE(k.at, 0), u.userid
	FROM topo_edges e
		JOIN JSON_TABLE(e.attrs, '$.shadow_ack[*]' COLUMNS (device_id BIGINT UNSIGNED PATH '$.device_id', remote_key VARCHAR(300) PATH '$.remote_key', at INT PATH '$.at', by_name VARCHAR(100) PATH '$.by')) k
		JOIN topo_nodes d ON d.id = k.device_id
		LEFT JOIN users u ON u.username = k.by_name COLLATE utf8mb4_bin
	WHERE e.id IN (SELECT id FROM copied_links);

UPDATE topo_link_state SET edge_id = NULL WHERE edge_id IS NOT NULL AND edge_id NOT IN (SELECT id FROM copied_links);

ALTER TABLE topo_link_state DROP FOREIGN KEY c_topo_link_state_2, DROP FOREIGN KEY c_topo_link_state_3, DROP FOREIGN KEY c_topo_link_state_4, DROP FOREIGN KEY c_topo_link_state_5;
ALTER TABLE topo_link_state DROP INDEX topo_link_state_5, DROP COLUMN claim_row_id, CHANGE COLUMN edge_id linkid bigint unsigned NULL;
ALTER TABLE topo_link_state
	ADD CONSTRAINT c_topo_link_state_2 FOREIGN KEY (local_port_id) REFERENCES topo_nodes (id) ON DELETE CASCADE,
	ADD CONSTRAINT c_topo_link_state_3 FOREIGN KEY (linkid) REFERENCES topo_link (topo_linkid) ON DELETE SET NULL,
	ADD CONSTRAINT c_topo_link_state_4 FOREIGN KEY (device_id) REFERENCES topo_nodes (id) ON DELETE SET NULL;
UPDATE ids SET table_name = 'topo_link', field_name = 'topo_linkid' WHERE table_name = 'topo_edges';
DROP TABLE topo_edges;
