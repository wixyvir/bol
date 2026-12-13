import secrets

# No 0/O, 1/l/I: ids are read aloud and typed from links.
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def new_id(length: int) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def is_valid_room_id(value: str) -> bool:
    return 4 <= len(value) <= 16 and all(c in _ALPHABET for c in value)
