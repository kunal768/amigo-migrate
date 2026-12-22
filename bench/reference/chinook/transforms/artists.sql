INSERT INTO chinook_app_next.artists (artist_id, name)
SELECT artist_id, name FROM amigo_landing.artist
WHERE artist_id >= :lo AND artist_id < :hi;
