INSERT INTO chinook_app_next.tracks (track_id, name, album_id, genre, composer, duration_ms, size_bytes,
                                     unit_price_cents)
SELECT t.track_id, t.name, t.album_id, g.name, t.composer, t.milliseconds, t.bytes, (t.unit_price * 100)::integer
FROM amigo_landing.track t
LEFT JOIN chinook_app_next.genres g ON g.genre_id = t.genre_id
WHERE t.track_id >= :lo AND t.track_id < :hi;
