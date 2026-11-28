-- topology-1-model.md §6.7.8 "One version for the installation" (2.133, task 145; FR-0 decision 13.3): the version of the normalization rules is one value for the installation, in the run row.
-- Idempotent: running it again changes nothing. The data of an installation has the version 1 (the constant of the code started at 1; the records of task 129 that had 24 were given 1 by mysql_migrate_decision.sql).
ALTER TABLE topo_run ADD COLUMN IF NOT EXISTS norm_version INT NOT NULL DEFAULT 1;
-- the version per record is dropped: the conversion is done for all data at once, so a version per record says nothing more (an unused column would only be a value that nothing reads)
ALTER TABLE topo_decision DROP COLUMN IF EXISTS norm_version;
