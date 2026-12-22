-- Creates the live `shop` schema of the MongoDB demo in staging and target, owned by amigo_writer.
CREATE SCHEMA shop AUTHORIZATION amigo_writer;
GRANT USAGE ON SCHEMA shop TO amigo_reader;

SET ROLE amigo_writer;
SET search_path = shop;
\i /amigo/shop/schema.sql
\i /amigo/shop/indexes.sql
\i /amigo/shop/constraints.sql
RESET ROLE;
RESET search_path;
