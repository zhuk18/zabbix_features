-- task 214 part 3: every row of an observation has a result, also the second row of one claim (outcome `duplicate_claim`). topo_observations.row_id is NOT NULL and the unique key of the result
-- table (it was, with NULL); claim_row_id is the row that holds the claim when the result is a duplicate_claim (the first row by the LLD sort order; ON DELETE SET NULL); the unique claim key
-- (itemid, local_port_ref, remote_key) becomes a non-unique index. Results that point to no row are removed (the next run writes them). Idempotent (information_schema; MariaDB and MySQL).
-- The new index is made before the old key goes: the foreign key on itemid needs an index.
DELIMITER //

CREATE PROCEDURE topology_migrate_observation_row_claim()
BEGIN
	DECLARE has_col INT DEFAULT 0;
	DECLARE has_uq INT DEFAULT 0;

	SELECT COUNT(*) INTO has_col FROM information_schema.columns
		WHERE table_schema = DATABASE() AND table_name = 'topo_observations' AND column_name = 'claim_row_id';
	IF has_col = 0 THEN
		DELETE FROM topo_observations WHERE row_id IS NULL;
		ALTER TABLE topo_observations MODIFY row_id BIGINT UNSIGNED NOT NULL;
		ALTER TABLE topo_observations ADD COLUMN claim_row_id BIGINT UNSIGNED NULL AFTER row_id;
		ALTER TABLE topo_observations ADD CONSTRAINT topo_observations_6 FOREIGN KEY (claim_row_id) REFERENCES topo_lld_row (topo_lld_rowid) ON DELETE SET NULL;
	END IF;

	SELECT COUNT(*) INTO has_uq FROM information_schema.statistics
		WHERE table_schema = DATABASE() AND table_name = 'topo_observations' AND index_name = 'topo_observations_uq' AND non_unique = 0;
	IF has_uq > 0 THEN
		ALTER TABLE topo_observations ADD KEY topo_observations_claim (itemid, local_port_ref, remote_key);
		ALTER TABLE topo_observations DROP INDEX topo_observations_uq;
	END IF;
END//

CALL topology_migrate_observation_row_claim()//
DROP PROCEDURE topology_migrate_observation_row_claim//

DELIMITER ;
