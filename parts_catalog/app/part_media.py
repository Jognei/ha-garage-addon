"""Tags and photos for parts. A part's photos belong to the part (not the vehicle's files): stored in
documents/parts/, listed with the part, deleted with it. Tags are one shared list, applied to any part.

API (blueprint):
  GET/POST /api/tags, PUT/DELETE /api/tags/<id>         the tag list (with how many parts use each)
  PUT /api/parts/<id>/tags                               {"tags": [names]} replaces, or {"add": [...], "remove": [...]}
  POST /api/parts/<id>/photos                            file "photo" / chunked "upload" / JSON {"url", "page_url"}
  POST /api/part-photos/<id>/main, DELETE /api/part-photos/<id>
  GET  /part-photos/<id>/<name>                          the image
  POST /api/parts/photos/adopt-documents                 move old "Part photo" files onto their parts (?dry_run=1)
"""
import ipaddress
import os
import re
import shutil
import socket
import urllib.parse
import urllib.request
import uuid

from flask import Blueprint, jsonify, request, send_from_directory

from . import db

bp = Blueprint("part_media", __name__)

PHOTO_DIR_NAME = "parts"
MAX_SIDE = 1200
MAX_DOWNLOAD = 15 * 1024 * 1024

# Tags new installs start with, and where the old free-text categories go.
DEFAULT_TAGS = ["Engine", "Cooling", "Fuel & Air", "Ignition", "Exhaust", "Transmission", "Drivetrain", "Suspension",
                "Steering", "Brakes", "Wheels & Tires", "Electrical", "Lighting", "Body", "Interior", "HVAC", "Fluids",
                "Hardware", "Tools"]
CATEGORY_TAGS = {
    "engine": "Engine", "belt drive": "Engine", "cooling system": "Cooling", "cooling": "Cooling", "fuel & air": "Fuel & Air",
    "fuel": "Fuel & Air", "ignition": "Ignition", "exhaust": "Exhaust", "exhaust & emission": "Exhaust",
    "transmission": "Transmission", "transmission (manual)": "Transmission", "transmission (automatic)": "Transmission",
    "brake & wheel hub": "Brakes", "brakes": "Brakes", "suspension": "Suspension", "steering": "Steering",
    "electrical": "Electrical", "body & lamp assembly": "Body", "body": "Body", "wiper & washer": "Body",
    "interior": "Interior", "heat & a/c": "HVAC", "hvac": "HVAC", "hardware": "Hardware", "tools": "Tools",
}
# extra tags from a part's name (the categories lump these in with something else)
NAME_TAGS = [(r"\b(lamp|light|bulb|headlight|lens)\b", "Lighting"),
             (r"\b(clutch|drive ?shaft|axle|differential|cv joint|flywheel|pilot bearing|release bearing|output shaft)\b", "Drivetrain"),
             (r"\b(oil|coolant|antifreeze|fluid)\b(?!.*\b(filter|pan|cap|plug|pump|seal|gasket|hose|sensor|housing)\b)", "Fluids")]


def photo_dir():
    d = os.path.join(db.DOC_DIR, PHOTO_DIR_NAME)
    os.makedirs(d, exist_ok=True)
    return d


def err(msg, code=400):
    return jsonify(error=msg), code


def body():
    return request.get_json(silent=True) or {}


# ---------- tags ----------

def tag_id(conn, name, create=True):
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:40]
    if not name:
        return None
    r = conn.execute("SELECT id FROM tags WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    if r:
        return r[0]
    if not create:
        return None
    n = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM tags").fetchone()[0]
    return conn.execute("INSERT INTO tags (name, sort) VALUES (?,?)", (name, n)).lastrowid


def tags_for_part(conn, part):
    """The tags a part gets from its category and name (used once, when tags arrive)."""
    out = []
    cat = (part["category"] or "").strip()
    if cat:
        out.append(CATEGORY_TAGS.get(cat.lower(), cat))
    for pat, t in NAME_TAGS:
        if re.search(pat, part["name"] or "", re.I) and t not in out:
            out.append(t)
    return out


def seed_tags(conn):
    for t in DEFAULT_TAGS:
        tag_id(conn, t)
    for p in conn.execute("SELECT id, name, category FROM parts").fetchall():
        for t in tags_for_part(conn, p):
            conn.execute("INSERT OR IGNORE INTO part_tags (part_id, tag_id) VALUES (?,?)", (p[0], tag_id(conn, t)))


def set_part_tags(conn, pid, tags=None, add=(), remove=()):
    if tags is not None:
        conn.execute("DELETE FROM part_tags WHERE part_id=?", (pid,))
        add = list(tags)
    for t in remove or ():
        tid = tag_id(conn, t, create=False)
        if tid:
            conn.execute("DELETE FROM part_tags WHERE part_id=? AND tag_id=?", (pid, tid))
    for t in add or ():
        tid = tag_id(conn, t)
        if tid:
            conn.execute("INSERT OR IGNORE INTO part_tags (part_id, tag_id) VALUES (?,?)", (pid, tid))


def as_list(v):
    if v is None:
        return None
    if isinstance(v, str):
        return [x for x in (s.strip() for s in v.split(",")) if x]
    return [str(x) for x in v]


@bp.route("/api/tags", methods=["GET", "POST"])
def api_tags():
    conn = db.connect()
    if request.method == "POST":
        tid = tag_id(conn, body().get("name"))
        if not tid:
            return err("Tag name required")
        conn.commit()
        return jsonify(id=tid)
    where, args = "", []
    if request.args.get("car_id"):
        from .server import to_int
        cid = request.args["car_id"]
        where, args = ("AND p.car_id IS NULL", []) if cid == "none" else ("AND p.car_id=?", [to_int(cid, "Vehicle")])
    return jsonify(db.rows(f"""SELECT t.id, t.name, t.sort, (SELECT COUNT(*) FROM part_tags pt JOIN parts p ON p.id=pt.part_id
                               WHERE pt.tag_id=t.id {where}) AS parts FROM tags t ORDER BY t.sort, t.name COLLATE NOCASE""", args))


@bp.route("/api/tags/<int:tid>", methods=["PUT", "DELETE"])
def api_tag(tid):
    conn = db.connect()
    if request.method == "DELETE":
        conn.execute("DELETE FROM tags WHERE id=?", (tid,))
        conn.commit()
        return jsonify(ok=True)
    b = body()
    name = re.sub(r"\s+", " ", str(b.get("name") or "")).strip()[:40]
    if name:
        other = conn.execute("SELECT id FROM tags WHERE name=? COLLATE NOCASE AND id<>?", (name, tid)).fetchone()
        if other:  # renaming onto an existing tag merges the two
            conn.execute("INSERT OR IGNORE INTO part_tags (part_id, tag_id) SELECT part_id, ? FROM part_tags WHERE tag_id=?",
                         (other[0], tid))
            conn.execute("DELETE FROM tags WHERE id=?", (tid,))
            conn.commit()
            return jsonify(ok=True, merged_into=other[0])
        conn.execute("UPDATE tags SET name=? WHERE id=?", (name, tid))
    if b.get("sort") is not None:
        conn.execute("UPDATE tags SET sort=? WHERE id=?", (int(b["sort"]), tid))
    conn.commit()
    return jsonify(ok=True)


@bp.route("/api/parts/<int:pid>/tags", methods=["PUT"])
def api_part_tags(pid):
    conn = db.connect()
    if not conn.execute("SELECT 1 FROM parts WHERE id=?", (pid,)).fetchone():
        return err("No such part", 404)
    b = body()
    set_part_tags(conn, pid, as_list(b.get("tags")), as_list(b.get("add")) or (), as_list(b.get("remove")) or ())
    conn.commit()
    return jsonify(tags=part_tag_names(pid))


def part_tag_names(pid):
    return [r["name"] for r in db.rows("""SELECT t.name FROM tags t JOIN part_tags pt ON pt.tag_id=t.id WHERE pt.part_id=?
                                          ORDER BY t.sort, t.name COLLATE NOCASE""", (pid,))]


# ---------- photos ----------

def photo_url(ph):
    return f"part-photos/{ph['id']}/{ph['filename']}"


def part_photos(pid):
    rows = db.rows("SELECT * FROM part_photos WHERE part_id=? ORDER BY sort, id", (pid,))
    for r in rows:
        r["url"] = photo_url(r)
    return rows


def enrich(parts):
    """Add tags and the main photo to rows from the parts list (two queries for the lot)."""
    if not parts:
        return parts
    ids = [p["id"] for p in parts]
    marks = ",".join("?" * len(ids))
    tags, photos, counts = {}, {}, {}
    for r in db.rows(f"""SELECT pt.part_id, t.name FROM part_tags pt JOIN tags t ON t.id=pt.tag_id
                         WHERE pt.part_id IN ({marks}) ORDER BY t.sort, t.name COLLATE NOCASE""", ids):
        tags.setdefault(r["part_id"], []).append(r["name"])
    for r in db.rows(f"SELECT * FROM part_photos WHERE part_id IN ({marks}) ORDER BY sort, id", ids):
        counts[r["part_id"]] = counts.get(r["part_id"], 0) + 1
        photos.setdefault(r["part_id"], r)
    for p in parts:
        p["tags"] = tags.get(p["id"], [])
        ph = photos.get(p["id"])
        p["photo"] = photo_url(ph) if ph else None
        p["photo_count"] = counts.get(p["id"], 0)
    return parts


def save_image(src, dst_name=None):
    """Read an image (path or file object), make it upright, at most MAX_SIDE, as JPEG on white; return its filename."""
    from PIL import Image, ImageOps
    name = dst_name or f"{uuid.uuid4().hex[:12]}.jpg"
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        im.thumbnail((MAX_SIDE, MAX_SIDE))
        if im.mode in ("RGBA", "LA", "P"):  # product pictures often have a transparent background
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, "white")
            bg.paste(im, mask=im.split()[-1])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        im.save(os.path.join(photo_dir(), name), "JPEG", quality=85)
    return name


def add_photo(pid, filename, source="own", source_url="", page_url="", main=False):
    conn = db.connect()
    if main:
        conn.execute("UPDATE part_photos SET sort=sort+1 WHERE part_id=?", (pid,))
        sort = 0
    else:
        sort = conn.execute("SELECT COALESCE(MAX(sort), -1) + 1 FROM part_photos WHERE part_id=?", (pid,)).fetchone()[0]
    i = conn.execute("INSERT INTO part_photos (part_id, filename, source, source_url, page_url, sort) VALUES (?,?,?,?,?,?)",
                     (pid, filename, source, source_url or "", page_url or "", sort)).lastrowid
    conn.commit()
    return i


def remove_photo_file(filename):
    try:
        os.remove(os.path.join(photo_dir(), filename))
    except OSError:
        pass


def delete_part_photos(pid):
    """Called before a part is deleted: its photo files go with it."""
    for r in db.rows("SELECT filename FROM part_photos WHERE part_id=?", (pid,)):
        remove_photo_file(r["filename"])


def copy_media(src, dst):
    """A part split off another one starts with its tags and its own copies of its photos."""
    conn = db.connect()
    conn.execute("INSERT OR IGNORE INTO part_tags (part_id, tag_id) SELECT ?, tag_id FROM part_tags WHERE part_id=?", (dst, src))
    for ph in part_photos(src):
        name = f"{uuid.uuid4().hex[:12]}{os.path.splitext(ph['filename'])[1]}"
        try:
            shutil.copyfile(os.path.join(photo_dir(), ph["filename"]), os.path.join(photo_dir(), name))
        except OSError:
            continue
        conn.execute("INSERT INTO part_photos (part_id, filename, source, source_url, page_url, sort) VALUES (?,?,?,?,?,?)",
                     (dst, name, ph["source"], ph["source_url"], ph["page_url"], ph["sort"]))
    conn.commit()


def merge_media(conn, src, dst):
    """`src` is about to be merged into `dst`: hand over its tags and any photo `dst` doesn't have.
    Returns the leftover photo files, to remove once the merge is saved. Doesn't commit."""
    def content(name):
        try:
            with open(os.path.join(photo_dir(), name), "rb") as f:
                return f.read()
        except OSError:
            return None
    conn.execute("INSERT OR IGNORE INTO part_tags (part_id, tag_id) SELECT ?, tag_id FROM part_tags WHERE part_id=?", (dst, src))
    have = [content(ph["filename"]) for ph in part_photos(dst)]
    extra = []
    for ph in part_photos(src):
        data = content(ph["filename"])
        if data is None or data in have:
            extra.append(ph["filename"])
            continue
        have.append(data)
        conn.execute("""UPDATE part_photos SET part_id=?, sort=(SELECT COALESCE(MAX(sort), -1) + 1 FROM part_photos WHERE part_id=?)
                        WHERE id=?""", (dst, dst, ph["id"]))
    return extra


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_public(url):
    """Only fetch http(s) addresses on the public internet (not the LAN, Home Assistant or this machine)."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("The picture address must start with http:// or https://")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))
    except OSError:
        raise ValueError(f"Couldn't find {u.hostname}") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise ValueError("That address isn't on the public internet")


def download_image(url):
    check_public(url)
    opener = urllib.request.build_opener(_SafeRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": "GarageAddon/1.0 (Home Assistant add-on; part photo)",
                                               "Accept": "image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8"})
    with opener.open(req, timeout=30) as r:
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        data = r.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise ValueError("That picture is over 15 MB")
    if ctype and not ctype.startswith("image/") and ctype != "application/octet-stream":
        raise ValueError(f"That address is a {ctype or 'web page'}, not a picture. Use the picture's own address.")
    import io
    try:
        return save_image(io.BytesIO(data))
    except Exception:  # noqa: BLE001 - not an image Pillow can read
        raise ValueError("Couldn't read that picture (JPEG, PNG, WebP or GIF work)") from None


@bp.route("/api/parts/<int:pid>/photos", methods=["GET", "POST"])
def api_part_photos(pid):
    if not db.row("SELECT 1 AS x FROM parts WHERE id=?", (pid,)):
        return err("No such part", 404)
    if request.method == "GET":
        return jsonify(part_photos(pid))
    main = str(request.values.get("main", "")).lower() in ("1", "true", "yes")
    if request.files.get("photo") or request.form.get("upload"):
        from .server import finished_upload, BadInput
        try:
            f = request.files.get("photo") or finished_upload(request.form.get("upload"), "photo")
        except BadInput as e:
            return err(str(e), getattr(e, "code", 400))
        tmp = os.path.join(photo_dir(), f"in-{uuid.uuid4().hex}")
        f.save(tmp)
        try:
            name = save_image(tmp)
        except Exception:  # noqa: BLE001
            return err("Couldn't read that photo. Save it as JPEG or PNG.")
        finally:
            remove_photo_file(os.path.basename(tmp))
        return jsonify(id=add_photo(pid, name, "own", main=main or not part_photos(pid)), photos=part_photos(pid))
    b = body()
    url = str(b.get("url") or "").strip()
    if not url:
        return err("Send a photo file, or the address of a picture as url")
    try:
        name = download_image(url)
    except ValueError as e:
        return err(str(e))
    except OSError as e:
        return err(f"Couldn't download that picture ({getattr(e, 'code', '') or e.__class__.__name__})")
    replace = bool(b.get("replace"))
    if replace:  # swap out earlier web pictures, keep the ones taken by hand
        for r in db.rows("SELECT id, filename FROM part_photos WHERE part_id=? AND source IN ('web','similar')", (pid,)):
            db.execute("DELETE FROM part_photos WHERE id=?", (r["id"],))
            remove_photo_file(r["filename"])
    # "similar": a picture of the same kind of part, not this exact one; it never goes in front of a better photo
    similar = bool(b.get("similar"))
    better = ("'own'" if not similar else "'own','web'")
    has_better = db.row(f"SELECT 1 AS x FROM part_photos WHERE part_id=? AND source IN ({better})", (pid,))
    i = add_photo(pid, name, "similar" if similar else "web", url, b.get("page_url") or "",
                  main=bool(b.get("main")) or not has_better)
    return jsonify(id=i, photos=part_photos(pid))


@bp.route("/api/part-photos/<int:phid>/main", methods=["POST"])
def api_photo_main(phid):
    ph = db.row("SELECT * FROM part_photos WHERE id=?", (phid,))
    if not ph:
        return err("No such photo", 404)
    db.execute("UPDATE part_photos SET sort=sort+1 WHERE part_id=?", (ph["part_id"],))
    db.execute("UPDATE part_photos SET sort=0 WHERE id=?", (phid,))
    return jsonify(photos=part_photos(ph["part_id"]))


@bp.route("/api/part-photos/<int:phid>", methods=["DELETE"])
def api_photo_delete(phid):
    ph = db.row("SELECT * FROM part_photos WHERE id=?", (phid,))
    if not ph:
        return err("No such photo", 404)
    db.execute("DELETE FROM part_photos WHERE id=?", (phid,))
    remove_photo_file(ph["filename"])
    return jsonify(photos=part_photos(ph["part_id"]))


@bp.route("/part-photos/<int:phid>/<path:name>")
def photo_file(phid, name):
    ph = db.row("SELECT filename FROM part_photos WHERE id=?", (phid,))
    if not ph:
        return err("No such photo", 404)
    return send_from_directory(photo_dir(), ph["filename"], max_age=86400)


# ---------- old "Part photo" files -> part photos ----------

def _norm(s):
    s = re.sub(r"\s*\(photo \d+\)\s*$", "", s or "", flags=re.I)
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def split_title(title):
    """A file title lists the parts in the picture, comma separated (names can hold commas inside brackets)."""
    out, depth, cur = [], 0, ""
    for ch in re.sub(r"\s*\(photo \d+\)\s*$", "", title or "", flags=re.I):
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x.strip() for x in out if x.strip()]


@bp.route("/api/parts/photos/adopt-documents", methods=["POST"])
def api_adopt_documents():
    """Each "Part photo" file becomes a photo of the part(s) its title names (same vehicle, else unassigned).
    A file whose every name matched is removed from the files; the rest are listed and left alone."""
    dry = str(request.args.get("dry_run", "")).lower() in ("1", "true", "yes")
    report = {"moved": [], "left": []}
    for d in db.rows("SELECT * FROM documents WHERE kind='Part photo' ORDER BY id"):
        names = split_title(d["title"])
        cands = db.rows("SELECT id, name FROM parts WHERE car_id IS ? OR car_id IS NULL", (d["car_id"],))
        hits, missing = [], []
        for n in names:
            m = [p for p in cands if _norm(p["name"]) == _norm(n)]
            if m:
                hits += [p for p in m if p not in hits]
            else:
                missing.append(n)
        entry = {"document": d["id"], "title": d["title"], "parts": [p["id"] for p in hits], "not_found": missing}
        if not hits or missing:
            report["left"].append(entry)
            continue
        report["moved"].append(entry)
        if dry:
            continue
        src = os.path.join(db.DOC_DIR, d["filename"])
        try:
            for p in hits:  # each part gets its own copy: photos live and die with their part
                add_photo(p["id"], save_image(src), "own")
        except Exception as e:  # noqa: BLE001
            entry["error"] = str(e)
            continue
        db.execute("DELETE FROM documents WHERE id=?", (d["id"],))
        try:
            os.remove(src)
        except OSError:
            pass
    report["dry_run"] = dry
    return jsonify(report)
