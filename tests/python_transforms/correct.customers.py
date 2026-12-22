# amigo: python
# legacy.customers -> app_next.customers, the same rules as correct.customers.sql. created_at is
# sent with its zone name, so Postgres resolves daylight-saving gaps and overlaps the way
# AT TIME ZONE 'America/New_York' does.


def transform(rows):
    for r in rows:
        name = r["full_name"]
        first, _, rest = name.partition(" ")
        yield {
            "id": r["id"],
            "first_name": first,
            "last_name": rest or None,
            "email": r["email"],
            "phone": r["phone"],
            "created_at": r["created_at"] + " America/New_York",
        }
