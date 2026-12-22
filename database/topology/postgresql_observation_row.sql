-- task 213 part 1: the result table topo_observations (written by the run only) points to the row of the observation that LLD wrote (topo_lld_row, made by the server upgrade patches
-- 8010010 to 8010017, which the upgrade framework writes for PostgreSQL too). PostgreSQL version of mysql_migrate_observation_row.sql. NOT RUN: no PostgreSQL role was available (task 213).
-- The order of the rows that the run reads is (if_index, row_json) as LLD sorts them; on PostgreSQL the query has to compare row_json with COLLATE "C" (byte order, as the sort in LLD and
-- utf8mb4_bin do); the query of the executors says so in a comment.
DO $$
BEGIN
	IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'topo_observations' AND column_name = 'row_id') THEN
		DELETE FROM topo_observations;
		ALTER TABLE topo_observations ADD COLUMN row_id bigint NULL;
		ALTER TABLE topo_observations ADD CONSTRAINT topo_observations_5 UNIQUE (row_id);
		ALTER TABLE topo_observations ADD CONSTRAINT topo_observations_5_fk FOREIGN KEY (row_id) REFERENCES topo_lld_row (topo_lld_rowid) ON DELETE CASCADE;
	END IF;
END
$$;
