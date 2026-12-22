"""Column names that look personal: the one list (CLAUDE.md). The profiler gives such columns no top values,
and feedback.py strips them to name and type in any profile for an endpoint not marked internal.
Nothing else defines its own list."""

import re

PERSONAL = re.compile(r"(e_?mail|phone|fax|mobile|password|passwd|pwd|secret|token|ssn|social|passport|"
                      r"card|iban|account|birth|dob|salary|address|street|postal|zip|name|ip_?addr|"
                      r"latitude|longitude|picture|photo)", re.IGNORECASE)


KEY = re.compile(r"(^|_)[iI][dD]$|[a-z]Id$")  # address_id, ADDRESS_ID, AddressId: a key, not an address


def looks_personal(column: str) -> bool:
    """For a dotted document path, the last part decides: `customer.email` yes, `customer.id` no. A column
    named like a key (`address_id`) holds a key, not personal data."""
    last = column.rsplit(".", 1)[-1].replace("[]", "")
    return bool(PERSONAL.search(last)) and not KEY.search(last)
