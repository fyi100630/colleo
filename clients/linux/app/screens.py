"""What each display is for (ColleoCore/Screens.swift).

`none`: Colleo and the user share it. `mine`: agents never act or show anything
there. `dashboard`, `wall` and `control` are filled with a page of their own.
With one display nothing is set aside, whatever was chosen for it earlier.
"""

ROLES = ("none", "mine", "dashboard", "wall", "control")


def is_pad(name):
    """A tablet used as a second screen, by the name it gives itself."""
    return "ipad" in name.lower() or "sidecar" in name.lower()


def plan(displays, chosen):
    """`displays`: [{key, name, primary, ...}]. Returns ({key: role}, the shared one's key, the reserved keys)."""
    if len(displays) < 2:
        return {}, displays[0]["key"] if displays else None, set()
    ordered = sorted(displays, key=lambda d: not d["primary"])
    roles = {d["key"]: chosen.get(d["key"]) or ("control" if is_pad(d["name"]) else "none") for d in ordered}
    keys = [d["key"] for d in ordered]
    # Agents need somewhere to work: a free display, else one that only shows
    # things, else the main one after all.
    free = next((k for k in keys if roles[k] == "none"), None)
    free = free or next((k for k in reversed(keys) if roles[k] != "mine"), None) or keys[0]
    if roles[free] == "mine":
        roles[free] = "none"
    return roles, free, {k for k in keys if roles[k] != "none" and k != free}


def choose(displays, chosen, key, role):
    """The new choices. On a tablet "shared" is a choice too, else it would get the tablet's app again."""
    pad = any(d["key"] == key and is_pad(d["name"]) for d in displays)
    out = {k: v for k, v in chosen.items() if k != key}
    if role in ROLES and (role != "none" or pad):
        out[key] = role
    return out
