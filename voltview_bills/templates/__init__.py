"""Registry of fixed-rules templates. Add a supplier by adding a module with
matches(doc) and parse(doc), then listing it here."""
from . import unicorn_water

TEMPLATES = [unicorn_water]


def find_template(doc):
    for t in TEMPLATES:
        if t.matches(doc):
            return t
    return None
