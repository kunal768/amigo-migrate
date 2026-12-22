# amigo: python
# Planted bug 2 in Python: full_name cut to 50 characters before the split.


def transform(rows):
    for r in rows:
        first, _, rest = r["full_name"][:50].partition(" ")
        yield {"id": r["id"], "first_name": first, "last_name": rest or None, "email": r["email"],
               "phone": r["phone"], "created_at": r["created_at"] + " America/New_York"}
