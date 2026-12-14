-- Creates the live `app` schema in staging and target, owned by amigo_writer.
-- The DDL itself lives in /amigo/target_schema.sql with unqualified names, so
-- the engine can create `app_next` from the same file by changing search_path.
CREATE SCHEMA app AUTHORIZATION amigo_writer;
GRANT USAGE ON SCHEMA app TO amigo_reader;

SET ROLE amigo_writer;
SET search_path = app;
\i /amigo/target_schema.sql
\i /amigo/target_indexes.sql
\i /amigo/target_constraints.sql
RESET ROLE;
RESET search_path;
