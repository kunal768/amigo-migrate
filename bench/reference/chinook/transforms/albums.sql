INSERT INTO chinook_app_next.albums (album_id, title, artist_id)
SELECT album_id, title, artist_id FROM amigo_landing.album
WHERE album_id >= :lo AND album_id < :hi;
