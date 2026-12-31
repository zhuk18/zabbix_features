-- One-time script for the lab database, task 264 Part 0 (D250). Not a patch: patches 8010059-8010064 are removed from the code, and dbversion stays.
-- Stop Zabbix server first; a server built before Part 0 reads drules.target_type. Run once:  mysql -uzabbix zabbix < 264-part0.sql
-- A rule of the old kind becomes an ordinary rule with the range of its subnets (iprange is kept), disabled, so nothing is scanned without a word.
UPDATE drules SET status = 1 WHERE target_type = 1;
DELETE FROM topo_decision WHERE kind = 'no_host';
DROP TABLE topo_crawl_target;
ALTER TABLE drules DROP COLUMN target_type;
