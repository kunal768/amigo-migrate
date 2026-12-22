INSERT INTO chinook_app_next.genres (genre_id, name)
SELECT genre_id, name FROM amigo_landing.genre
WHERE genre_id >= :lo AND genre_id < :hi;
