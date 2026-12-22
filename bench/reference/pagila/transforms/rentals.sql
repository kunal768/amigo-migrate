WITH chunk AS (
    SELECT * FROM amigo_landing.rental
    WHERE rental_id >= :lo AND rental_id < :hi
), rejected AS (
    INSERT INTO amigo_meta.rejected_rows (run_id, table_name, source_key, reason)
    SELECT :run_id, 'rentals', r.rental_id::text, 'return_before_rental'
    FROM chunk r
    WHERE r.return_date < r.rental_date
)
INSERT INTO pagila_app_next.rentals (rental_id, customer_id, inventory_id, staff_id, rented_at, returned_at)
SELECT r.rental_id, r.customer_id, r.inventory_id, r.staff_id, r.rental_date, r.return_date
FROM chunk r
WHERE r.return_date IS NULL OR r.return_date >= r.rental_date;
