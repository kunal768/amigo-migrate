-- Foreign keys, added NOT VALID after the load and then validated.
ALTER TABLE albums        ADD CONSTRAINT albums_artist_fk        FOREIGN KEY (artist_id)   REFERENCES artists (artist_id);
ALTER TABLE tracks        ADD CONSTRAINT tracks_album_fk         FOREIGN KEY (album_id)    REFERENCES albums (album_id);
ALTER TABLE invoices      ADD CONSTRAINT invoices_customer_fk    FOREIGN KEY (customer_id) REFERENCES customers (customer_id);
ALTER TABLE invoice_lines ADD CONSTRAINT invoice_lines_invoice_fk FOREIGN KEY (invoice_id) REFERENCES invoices (invoice_id);
ALTER TABLE invoice_lines ADD CONSTRAINT invoice_lines_track_fk  FOREIGN KEY (track_id)    REFERENCES tracks (track_id);
