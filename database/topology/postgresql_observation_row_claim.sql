-- task 214 part 3: PostgreSQL version of mysql_migrate_observation_row_claim.sql. NOT RUN: no PostgreSQL role was available (task 213 left it so; Dima: PostgreSQL is not measured now).
DO $$
BEGIN
	IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'topo_observations' AND column_name = 'claim_row_id') THEN
		DELETE FROM topo_observations WHERE row_id IS NULL;
		ALTER TABLE topo_observations ALTER COLUMN row_id SET NOT NULL;
		ALTER TABLE topo_observations ADD COLUMN claim_row_id bigint NULL;
		ALTER TABLE topo_observations ADD CONSTRAINT topo_observations_6 FOREIGN KEY (claim_row_id) REFERENCES topo_lld_row (topo_lld_rowid) ON DELETE SET NULL;
	END IF;
	IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'topo_observations_uq') THEN
		CREATE INDEX IF NOT EXISTS topo_observations_claim ON topo_observations (itemid, local_port_ref, remote_key);
		ALTER TABLE topo_observations DROP CONSTRAINT topo_observations_uq;
	END IF;
END
$$;
