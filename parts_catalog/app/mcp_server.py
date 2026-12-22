"""MCP (Model Context Protocol) endpoint so AI agents can work with the garage: POST /mcp (Streamable HTTP, JSON replies).

Off until an agent key is created under Settings › AI agents. Clients send it as `Authorization: Bearer <key>`.
Tools reuse the app's own JSON API (an internal test client), so validation and side effects match the UI.
Reaching it from another device needs the add-on's direct network access (or phone access on a PC install).
"""
import hmac
import json

from flask import Blueprint, current_app, jsonify, request

bp = Blueprint("mcp", __name__)
PROTOCOL = "2025-06-18"
INTERNAL = "parts_catalog.internal"   # WSGI environ flag for the tools' internal API calls (not settable over HTTP)

VEHICLE = {"type": "string", "description": "Vehicle id, or part of its name (case-insensitive), e.g. 'wagon'"}
STATUSES = ["Needed", "Check", "Ordered", "On hand", "Installed"]
NEEDED = {"type": "boolean", "description": "Needed now: counts as overdue until logged (false clears it)"}
PART_FIELDS = {
    "name": {"type": "string"}, "part_number": {"type": "string"}, "brand": {"type": "string"},
    "category": {"type": "string"}, "qty": {"type": "integer"}, "price": {"type": "number", "description": "Price each"},
    "status": {"type": "string", "enum": STATUSES}, "supplier": {"type": "string"}, "order_ref": {"type": "string"},
    "purchased_date": {"type": "string", "description": "YYYY-MM-DD"}, "location": {"type": "string"},
    "installed_mileage": {"type": "integer"}, "installed_date": {"type": "string"}, "url": {"type": "string"},
    "notes": {"type": "string"},
    "tags": {"type": "array", "items": {"type": "string"},
             "description": "Tags such as Engine, Transmission, Suspension, Interior (new names are created)"},
}
TAG_LIST = {"type": "array", "items": {"type": "string"}}


def _tool(name, description, props=None, required=()):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": props or {}, "required": list(required)}}


TOOLS = [
    _tool("list_vehicles", "All vehicles with odometer, overdue / due-soon counts, every schedule (most urgent first) and open parts; "
                           "hidden = sold or stored."),
    _tool("get_vehicle", "One vehicle in detail: every service schedule with its due mileage/date and state, recent odometer readings, "
                         "and a yearly mileage estimate.",
          {"vehicle": VEHICLE}, ["vehicle"]),
    _tool("whats_due", "Services that are overdue or due soon (and schedules never done, missing the last-done mileage or date "
                       "their interval counts from, or dismissed until a date), for one vehicle or all that aren't hidden.",
          {"vehicle": VEHICLE}),
    _tool("list_services", "Service history of a vehicle, newest first, each with its id.",
          {"vehicle": VEHICLE, "limit": {"type": "integer", "default": 20}}, ["vehicle"]),
    _tool("update_service", "Correct a logged service (id from list_services): its title, date, mileage, cost, notes or who did it. "
                            "Fields left out stay as they are, and so do the schedules it reset and the parts it used.",
          {"service_id": {"type": "integer"}, "title": {"type": "string"}, "date": {"type": "string", "description": "YYYY-MM-DD"},
           "mileage": {"type": "integer"}, "cost": {"type": "number"}, "notes": {"type": "string"},
           "done_by": {"type": "string", "description": "DIY or shop name"}},
          ["service_id"]),
    _tool("delete_service", "Delete a logged service, e.g. one logged on the wrong vehicle (id from list_services). The schedules "
                            "it reset go back to when they were last done before it, and the odometer reading it logged is "
                            "removed; the parts it used go back to On hand, "
                            "and the ones it took from a larger row go back onto that row unless either was edited since.",
          {"service_id": {"type": "integer"}}, ["service_id"]),
    _tool("update_mileage", "Record an odometer reading. The odometer only moves forward unless correct=true.",
          {"vehicle": VEHICLE, "mileage": {"type": "integer"}, "date": {"type": "string", "description": "YYYY-MM-DD, default today"},
           "correct": {"type": "boolean", "description": "Allow a lower reading (fixing a typo)"}}, ["vehicle", "mileage"]),
    _tool("log_service", "Log a completed service. Mileage defaults to the current odometer when the service is dated today. "
                         "Matching schedules reset; listed parts become Installed at that mileage.",
          {"vehicle": VEHICLE, "title": {"type": "string"}, "date": {"type": "string", "description": "YYYY-MM-DD, default today"},
           "mileage": {"type": "integer"}, "cost": {"type": "number"}, "notes": {"type": "string"},
           "done_by": {"type": "string", "description": "DIY or shop name"},
           "schedules": {"type": "array", "items": {"type": "string"}, "description": "Schedule titles this service satisfied, e.g. ['Engine oil & filter']"},
           "part_ids": {"type": "array", "items": {"type": "integer"}, "description": "Parts used (ids from list_parts)"}},
          ["vehicle", "title"]),
    _tool("add_schedule", "Add a service schedule (interval by miles and/or months) with when it was last done. With no interval "
                          "and needed=true it's a one-off job to do, which leaves the list once logged.",
          {"vehicle": VEHICLE, "title": {"type": "string"}, "interval_miles": {"type": "integer"}, "interval_months": {"type": "integer"},
           "last_date": {"type": "string"}, "last_mileage": {"type": "integer"}, "notes": {"type": "string"}, "needed": NEEDED},
          ["vehicle", "title"]),
    _tool("update_schedule", "Change a service schedule: its title, intervals, when it was last done, notes, or whether it's "
                             "needed now. Fields left out stay as they are.",
          {"vehicle": VEHICLE, "schedule": {"type": "string", "description": "Schedule id, or its title or part of it, e.g. 'oil'"},
           "title": {"type": "string"}, "interval_miles": {"type": "integer"}, "interval_months": {"type": "integer"},
           "last_date": {"type": "string", "description": "YYYY-MM-DD"}, "last_mileage": {"type": "integer"}, "notes": {"type": "string"},
           "needed": NEEDED},
          ["vehicle", "schedule"]),
    _tool("set_vehicle_notes", "Overall notes for a vehicle (history, quirks, mods). Replaces them, or adds a line with append=true.",
          {"vehicle": VEHICLE, "notes": {"type": "string"}, "append": {"type": "boolean"}}, ["vehicle", "notes"]),
    _tool("set_purchase", "Record when a vehicle was bought. It shows in its service history, and own_miles=true makes the yearly "
                          "mileage count only from the purchase (false: all miles). Fields left out stay as they are.",
          {"vehicle": VEHICLE, "date": {"type": "string", "description": "YYYY-MM-DD"},
           "mileage": {"type": "integer", "description": "Odometer when bought"}, "price": {"type": "number"},
           "seller": {"type": "string"}, "own_miles": {"type": "boolean"}}, ["vehicle"]),
    _tool("list_parts", "Parts, filtered by vehicle, status, tag and/or a search over name, part number and brand. Each has its "
                        "tags and whether it has a photo.",
          {"vehicle": VEHICLE, "status": {"type": "string", "enum": STATUSES}, "search": {"type": "string"},
           "tag": {"type": "string", "description": "Only parts with this tag (or any of several, comma-separated)"},
           "has_photo": {"type": "boolean", "description": "true = only parts with a photo, false = only parts without one"}}),
    _tool("get_part", "One part in full: details, tags and photos (each photo's id, source own/web and where it came from).",
          {"part_id": {"type": "integer"}}, ["part_id"]),
    _tool("add_parts", "Add one or more parts (e.g. from an order). Status defaults to Needed.",
          {"vehicle": {**VEHICLE, "description": VEHICLE["description"] + "; omit for unassigned"},
           "items": {"type": "array", "items": {"type": "object", "properties": PART_FIELDS, "required": ["name"]}}},
          ["items"]),
    _tool("update_part", "Change a part, e.g. its status (Ordered → On hand → Installed), installed mileage, or the vehicle it's for. "
                         "tags replaces the part's tags.",
          {"part_id": {"type": "integer"}, "vehicle": {**VEHICLE, "description": VEHICLE["description"] + "; moves the part to it"},
           **{k: v for k, v in PART_FIELDS.items()}}, ["part_id"]),
    _tool("list_tags", "The tag list (Engine, Transmission, Suspension, ...) with how many parts have each.",
          {"vehicle": {**VEHICLE, "description": VEHICLE["description"] + "; counts only that vehicle's parts"}}),
    _tool("tag_parts", "Add and/or remove tags on one or more parts. Tags that don't exist yet are created.",
          {"part_ids": {"type": "array", "items": {"type": "integer"}}, "add": TAG_LIST, "remove": TAG_LIST}, ["part_ids"]),
    _tool("edit_tag", "Rename a tag (renaming onto an existing tag merges them) or delete it from the list and every part.",
          {"tag": {"type": "string"}, "rename_to": {"type": "string"}, "delete": {"type": "boolean"}}, ["tag"]),
    _tool("set_part_photo", "Give a part a photo from a picture's web address (a direct image URL, e.g. a product picture). "
                            "It's downloaded and stored with the part. Photos taken by hand stay first; replace=true swaps "
                            "out earlier web pictures.",
          {"part_id": {"type": "integer"}, "image_url": {"type": "string"},
           "page_url": {"type": "string", "description": "The page the picture was found on, kept as its source"},
           "replace": {"type": "boolean"},
           "similar": {"type": "boolean", "description": "The picture shows the same kind of part, not this exact one "
                                                         "(labelled so on the part, and never put in front of a better photo)"}},
          ["part_id", "image_url"]),
    _tool("remove_part_photo", "Delete one of a part's photos (photo ids come from get_part).",
          {"photo_id": {"type": "integer"}}, ["photo_id"]),
]


class ToolError(Exception):
    pass


def call(method, path, payload=None):
    client = current_app.test_client()
    kw = {"environ_base": {INTERNAL: True, "REMOTE_ADDR": "127.0.0.1"}}
    if payload is not None:
        kw["json"] = payload
    r = client.open("/api" + path, method=method, **kw)
    data = r.get_json(silent=True)
    if r.status_code >= 400:
        raise ToolError((data or {}).get("error") or f"HTTP {r.status_code}")
    return data


def vehicle(ref):
    if ref in (None, ""):
        return None
    cars = call("GET", "/cars")
    s = str(ref).strip()
    if s.isdigit():
        hit = [c for c in cars if c["id"] == int(s)]
    else:
        hit = [c for c in cars if s.lower() in c["name"].lower()]
        exact = [c for c in hit if c["name"].lower() == s.lower()]
        hit = exact or hit
    if len(hit) > 1:
        hit = [c for c in hit if not c.get("archived")] or hit  # a hidden (sold, stored) vehicle gives way
    if not hit:
        raise ToolError(f"No vehicle matches {ref!r}. Vehicles: " + ", ".join(f"{c['id']}={c['name']}" for c in cars))
    if len(hit) > 1:
        raise ToolError(f"{ref!r} matches several vehicles: " + ", ".join(f"{c['id']}={c['name']}" for c in hit))
    return hit[0]


def match_schedule(up, t):
    """The schedule in `up` titled `t`, else the only one whose title contains it, else None."""
    exact = [u for u in up if u["title"].lower() == t.lower()]
    m = exact or [u for u in up if t.lower() in u["title"].lower()]
    if len(m) > 1 and not exact:
        raise ToolError(f"{t!r} matches several schedules: " + ", ".join(u["title"] for u in m))
    return m[0] if m else None


def find_service(sid):
    """(vehicle, service) for a logged service's id, looked up across every vehicle."""
    for c in call("GET", "/cars"):
        for s in call("GET", f"/cars/{c['id']}/services"):
            if str(s["id"]) == str(sid).strip():
                return c, s
    raise ToolError(f"No service with id {sid!r}. Service ids come from list_services.")


def due_row(u):
    return {k: u.get(k) for k in ("id", "title", "state", "due_mileage", "due_date", "miles_left", "days_left", "est_date",
                                  "interval_miles", "interval_months", "last_date", "last_mileage", "snoozed_until", "needed", "needed_since")}


def run_tool(name, a):
    if name == "list_vehicles":
        return [{"id": c["id"], "name": c["name"], "hidden": bool(c.get("archived")), "kind": c.get("kind"), "year": c.get("year"),
                 "odometer": c.get("mileage"), "odometer_date": c.get("mileage_date"),
                 "miles_per_year": (c.get("yearly") or {}).get("per_year"), "overdue": c["overdue"], "due_soon": c["due_soon"],
                 "next": [due_row(u) for u in call("GET", f"/cars/{c['id']}?manual=0")["upcoming"]], "parts_to_get": c["parts_open"],
                 "parts_on_hand": c["parts_on_hand"], "last_service": c["last_service"]} for c in call("GET", "/cars")]
    if name == "get_vehicle":
        c = call("GET", f"/cars/{vehicle(a['vehicle'])['id']}")
        c["upcoming"] = [due_row(u) for u in c["upcoming"]]
        return c
    if name == "whats_due":
        cars = [vehicle(a["vehicle"])] if a.get("vehicle") else [c for c in call("GET", "/cars") if not c.get("archived")]
        out = []
        for c in cars:
            up = call("GET", f"/cars/{c['id']}")["upcoming"]
            unknown = [u for u in up if u["state"] == "unknown"]
            done = [u for u in unknown if u["last_date"] is not None or u["last_mileage"] is not None]  # but nothing to count from
            out.append({"vehicle": c["name"], "odometer": c.get("mileage"),
                        "due": [due_row(u) for u in up if u["state"] in ("overdue", "soon")],
                        "never_done": [u["title"] for u in unknown if u not in done],
                        "missing_last_mileage": [u["title"] for u in done if u["interval_miles"] and u["last_mileage"] is None],
                        "missing_last_date": [u["title"] for u in done if u["interval_months"] and u["last_date"] is None],
                        "dismissed": [{"title": u["title"], "snoozed_until": u["snoozed_until"]}
                                      for u in up if u["state"] == "snoozed"]})
        return out
    if name == "list_services":
        rows = call("GET", f"/cars/{vehicle(a['vehicle'])['id']}/services")
        return rows[: int(a.get("limit") or 20)]
    if name == "update_service":
        c, s = find_service(a["service_id"])
        vals = {k: a[k] if k in a else s[k] for k in ("title", "date", "mileage", "cost", "notes", "done_by")}
        # the route saves the whole service, so its schedules and parts are sent back with it
        call("PUT", f"/services/{s['id']}", {**vals, "schedule_ids": s["schedule_ids"], "part_ids": [p["id"] for p in s["parts"]]})
        return next(x for x in call("GET", f"/cars/{c['id']}/services") if x["id"] == s["id"])
    if name == "delete_service":
        c, s = find_service(a["service_id"])
        call("DELETE", f"/services/{s['id']}")
        return {"deleted": s["id"], "vehicle": c["name"], "title": s["title"], "date": s["date"]}
    if name == "update_mileage":
        c = vehicle(a["vehicle"])
        call("POST", f"/cars/{c['id']}/mileage", {"mileage": a["mileage"], "date": a.get("date"), "correct": bool(a.get("correct"))})
        now = call("GET", f"/cars/{c['id']}")
        return {"vehicle": c["name"], "odometer": now["mileage"], "odometer_date": now["mileage_date"],
                "note": None if now["mileage"] == a["mileage"] else "Reading is lower than the current odometer; pass correct=true to lower it."}
    if name == "log_service":
        c = vehicle(a["vehicle"])
        if isinstance(a.get("schedules"), str):
            a["schedules"] = [a["schedules"]]
        if a.get("part_ids") is not None and not isinstance(a["part_ids"], list):
            raise ToolError("part_ids must be a list of part ids, e.g. [12]")
        for pid in a.get("part_ids") or []:  # checked before logging: a failure after it would make a retry log it twice
            try:
                call("GET", f"/parts/{int(str(pid))}")
            except (ToolError, ValueError):
                raise ToolError(f"No part with id {pid!r}. Part ids come from list_parts.") from None
        hits, unmatched = [], []
        if a.get("schedules"):
            up = call("GET", f"/cars/{c['id']}")["upcoming"]
            for t in a["schedules"]:
                u = match_schedule(up, t)
                (hits.append(u) if u else unmatched.append(t))
        sched_ids = [u["id"] for u in hits]
        payload = {k: a.get(k) for k in ("title", "date", "mileage", "cost", "notes", "done_by") if a.get(k) is not None}
        from .server import today
        if payload.get("mileage") is None and c.get("mileage") is not None and payload.get("date") in (None, today()):
            payload["mileage"] = c["mileage"]  # as the UI does: default to the current odometer, which is today's
        payload.update(schedule_ids=sched_ids, part_ids=a.get("part_ids") or [])
        r = call("POST", f"/cars/{c['id']}/services", payload)
        return {"logged": r, "vehicle": c["name"], "mileage": payload.get("mileage"), "schedules_reset": len(hits),
                "schedules_reset_titles": [u["title"] for u in hits], "schedules_not_found": unmatched}
    if name == "add_schedule":
        c = vehicle(a["vehicle"])
        item = {k: a.get(k) for k in ("title", "interval_miles", "interval_months", "last_date", "last_mileage", "notes", "needed")
                if a.get(k) is not None}
        return call("POST", f"/cars/{c['id']}/schedules", {"items": [item]})
    if name == "update_schedule":
        c = vehicle(a["vehicle"])
        up = call("GET", f"/cars/{c['id']}")["upcoming"]
        ref = str(a["schedule"]).strip()
        u = next((u for u in up if u["id"] == int(ref)), None) if ref.isdigit() else match_schedule(up, ref)
        if not u:
            raise ToolError(f"No schedule on {c['name']} matches {ref!r}. Schedules: " + ", ".join(f"{u['id']}={u['title']}" for u in up))
        call("PUT", f"/schedules/{u['id']}", {k: a[k] for k in ("title", "interval_miles", "interval_months", "last_date",
                                                                 "last_mileage", "notes", "needed") if a.get(k) is not None})
        u = next(x for x in call("GET", f"/cars/{c['id']}")["upcoming"] if x["id"] == u["id"])
        return {**due_row(u), "notes": u["notes"]}
    if name == "set_vehicle_notes":
        c = call("GET", f"/cars/{vehicle(a['vehicle'])['id']}")
        notes = str(a["notes"]).strip()
        if a.get("append") and c.get("notes"):
            notes = c["notes"].rstrip() + "\n" + notes
        call("PUT", f"/cars/{c['id']}", {"notes": notes})
        return {"vehicle": c["name"], "notes": notes}
    if name == "set_purchase":
        c = vehicle(a["vehicle"])
        names = {"date": "purchased_date", "mileage": "purchased_mileage", "price": "purchase_price", "seller": "purchased_from",
                 "own_miles": "own_miles"}
        call("PUT", f"/cars/{c['id']}", {col: a[k] for k, col in names.items() if k in a})
        now = call("GET", f"/cars/{c['id']}")
        return {"vehicle": now["name"], **{k: now[col] for k, col in names.items()},
                "since_purchase": call("GET", f"/cars/{c['id']}/mileage")["since_purchase"]}
    if name == "list_parts":
        q = []
        if a.get("vehicle"):
            q.append(f"car_id={vehicle(a['vehicle'])['id']}")
        if a.get("status"):
            q.append("status=" + a["status"].replace(" ", "%20"))
        from urllib.parse import quote
        if a.get("search"):
            q.append("q=" + quote(a["search"]))
        if a.get("tag"):
            q.append("tag=" + quote(a["tag"]))
        if a.get("has_photo") is not None:
            q.append("photo=" + ("1" if a["has_photo"] else "0"))
        keep = ("id", "name", "part_number", "brand", "tags", "qty", "status", "supplier", "price", "car",
                "installed_mileage", "installed_date", "notes", "photo_count")
        return [{k: p.get(k) for k in keep} for p in call("GET", "/parts" + ("?" + "&".join(q) if q else ""))]
    if name == "get_part":
        return call("GET", f"/parts/{int(a['part_id'])}")
    if name == "list_tags":
        qs = f"?car_id={vehicle(a['vehicle'])['id']}" if a.get("vehicle") else ""
        return [{"name": t["name"], "parts": t["parts"]} for t in call("GET", "/tags" + qs)]
    if name == "tag_parts":
        ids = a.get("part_ids")
        if not isinstance(ids, list) or not ids:
            raise ToolError("part_ids must be a list of part ids, e.g. [12, 15]")
        for pid in ids:  # all checked first, so a typo doesn't leave half the parts tagged
            try:
                call("GET", f"/parts/{int(str(pid))}")
            except (ToolError, ValueError):
                raise ToolError(f"No part with id {pid!r}. Part ids come from list_parts.") from None
        return [{"part_id": int(pid), **call("PUT", f"/parts/{int(pid)}/tags", {"add": a.get("add") or [], "remove": a.get("remove") or []})}
                for pid in ids]
    if name == "edit_tag":
        tags = call("GET", "/tags")
        t = next((t for t in tags if t["name"].lower() == str(a["tag"]).strip().lower()), None)
        if not t:
            raise ToolError(f"No tag {a['tag']!r}. Tags: " + ", ".join(x["name"] for x in tags))
        if a.get("delete"):
            call("DELETE", f"/tags/{t['id']}")
            return {"deleted": t["name"], "parts_untagged": t["parts"]}
        if not a.get("rename_to"):
            raise ToolError("Give rename_to, or delete=true")
        r = call("PUT", f"/tags/{t['id']}", {"name": a["rename_to"]})
        return {"renamed": t["name"], "to": a["rename_to"], "merged": "merged_into" in r}
    if name == "set_part_photo":
        r = call("POST", f"/parts/{int(a['part_id'])}/photos",
                 {"url": a["image_url"], "page_url": a.get("page_url") or "", "replace": bool(a.get("replace")),
                  "similar": bool(a.get("similar"))})
        return {"part_id": int(a["part_id"]), "photo_id": r["id"],
                "photos": [{k: p[k] for k in ("id", "source", "source_url", "page_url")} for p in r["photos"]]}
    if name == "remove_part_photo":
        r = call("DELETE", f"/part-photos/{int(a['photo_id'])}")
        return {"removed": int(a["photo_id"]), "photos_left": len(r["photos"])}
    if name == "add_parts":
        car_id = vehicle(a["vehicle"])["id"] if a.get("vehicle") else None
        ids = []
        for it in a.get("items") or []:
            ids.append(call("POST", "/parts", {**{k: v for k, v in it.items() if k in PART_FIELDS}, "car_id": car_id})["id"])  # tags too
        return {"added": len(ids), "part_ids": ids}
    if name == "update_part":
        pid = a["part_id"]
        vals = {k: v for k, v in a.items() if k in PART_FIELDS}
        if a.get("vehicle"):
            vals["car_id"] = vehicle(a["vehicle"])["id"]
        call("PUT", f"/parts/{pid}", vals)
        return call("GET", f"/parts/{pid}")
    raise ToolError(f"Unknown tool {name}")


def handle(msg):
    """One JSON-RPC message -> response dict, or None for notifications."""
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None
    ok = lambda result: {"jsonrpc": "2.0", "id": mid, "result": result}  # noqa: E731
    if method == "initialize":
        # the one version this server speaks, whatever the client asks for; the client decides whether to go on
        return ok({"protocolVersion": PROTOCOL,
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "garage", "title": "Garage (Parts Catalog)", "version": "1"},
                   "instructions": "Vehicles, service schedules and history, odometer readings and parts for the user's garage. "
                                   "Start with list_vehicles or whats_due. Vehicles can be named by id or part of their name."})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        try:
            result = run_tool(name, args)
            return ok({"content": [{"type": "text", "text": json.dumps(result, indent=1, default=str)}], "isError": False})
        except (ToolError, KeyError, ValueError, TypeError) as e:
            msg_ = str(e) if isinstance(e, ToolError) else f"Bad arguments: {e}"
            return ok({"content": [{"type": "text", "text": msg_}], "isError": True})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def agent_key():
    from .server import load_settings
    return load_settings().get("agent_key")


@bp.route("/mcp", methods=["POST", "GET", "DELETE"])
def mcp():
    key = agent_key()
    if not key:
        return jsonify(error="Agent access is off. Create an agent key in Settings › AI agents."), 403
    auth = request.headers.get("Authorization", "")
    if not hmac.compare_digest(auth.encode(), f"Bearer {key}".encode()):
        return jsonify(error="Missing or wrong agent key"), 401
    if request.method != "POST":
        return "", 405  # no server-initiated stream
    msg = request.get_json(silent=True)
    if msg is None:
        return jsonify({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}), 400
    if isinstance(msg, list):
        out = [r for r in (handle(m) for m in msg) if r is not None]
        return (jsonify(out), 200) if out else ("", 202)
    r = handle(msg)
    return (jsonify(r), 200) if r is not None else ("", 202)
