-- Indexes, added after the load.
CREATE INDEX albums_artist_id_idx ON albums (artist_id);
CREATE INDEX tracks_album_id_idx ON tracks (album_id);
CREATE INDEX customers_email_idx ON customers (email);
CREATE INDEX invoices_customer_id_idx ON invoices (customer_id);
CREATE INDEX invoice_lines_invoice_id_idx ON invoice_lines (invoice_id);
CREATE INDEX invoice_lines_track_id_idx ON invoice_lines (track_id);
