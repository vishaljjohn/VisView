"""Names from Contacts: typing a name anywhere in the app (naming a person, Quick name, "Who's this?") suggests names
from your Contacts. Off until you turn it on in Settings; then the Mac app (which is the one macOS asks for permission)
reads names, nicknames and birthdays and writes them to ~/Library/Application Support/VisView/contacts.json
(FG_CONTACTS overrides), again every time it opens. Nothing else is read (no numbers, addresses or photos), and
nothing leaves the Mac. Turning it off deletes that file.
A named person with a matching contact gets the contact's birthday (with the year) if they have none yet, for the
birthday memories and ages.
GET /api/contacts -> {on, synced, names: [...]} · POST /api/contacts/birthdays (fill birthdays now)"""
import json
import os
import re

CTX = {}


def init(ctx):
    CTX.update(ctx)


def path():
    return os.environ.get("FG_CONTACTS") or os.path.join(CTX["support"], "contacts.json")


def load():
    try:
        with open(path()) as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def names(d):
    out, seen = [], set()
    for p in d.get("people", []):
        for n in (p.get("name"), p.get("nickname")):
            n = (n or "").strip()
            if n and n.lower() not in seen:
                seen.add(n.lower())
                out.append(n)
    return sorted(out, key=str.lower)


def fill_birthdays(c):
    d = load()
    by_name = {}
    for p in d.get("people", []):
        b = p.get("birthday") or ""
        if re.match(r"^\d{4}-\d\d-\d\d$", b):
            for n in (p.get("name"), p.get("nickname")):
                if n:
                    by_name.setdefault(n.strip().lower(), set()).add(b)
    if not by_name:
        return 0
    try:
        have = {r[0] for r in c.execute("SELECT person_id FROM person_birthdays")}
    except Exception:  # noqa: BLE001  (birthdays table not made yet)
        return 0
    n = 0
    for pid, name in c.execute("SELECT id, name FROM persons WHERE name IS NOT NULL AND name<>'' AND hidden=0").fetchall():
        bs = by_name.get(name.strip().lower())
        if pid in have or not bs or len(bs) != 1:   # two contacts with that name and different birthdays: leave it
            continue
        c.execute("INSERT OR REPLACE INTO person_birthdays(person_id, birthday) VALUES(?,?)", (pid, next(iter(bs))))
        n += 1
    c.commit()
    return n


def after_scan():
    c = CTX["db"]()
    try:
        fill_birthdays(c)
    finally:
        c.close()


def handle_get(p, q, c):
    if p == "/api/contacts":
        d = load()
        return {"on": bool(d), "synced": d.get("synced"), "count": len(d.get("people", [])), "names": names(d)}
    return None


def handle_post(p, body, c):
    if p == "/api/contacts/birthdays":
        return {"ok": True, "filled": fill_birthdays(c)}
    return None
