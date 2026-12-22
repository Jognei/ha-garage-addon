"""Part tags and part photos: seeding tags from categories, tag filters, photos stored with the part,
pictures from a web address (public addresses only), moving old "Part photo" files onto their parts."""
import io
import os
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("PARTS_CATALOG_DATA", tempfile.mkdtemp())

from app import db, epc, epc_api, part_media, server  # noqa: E402
from app.server import app  # noqa: E402


def png(color=(200, 30, 30, 255), size=(40, 30)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", size, color).save(buf, "PNG")
    return buf.getvalue()


class PartMediaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.saved = (db.DATA_DIR, db.DB_PATH, db.DOC_DIR, epc.EPC_DIR, epc.EPC_DB, epc.FILES_DIR, server.SETTINGS_PATH)
        db._local.conn = None
        epc.close()
        db.DATA_DIR = cls.tmp
        db.DB_PATH = os.path.join(cls.tmp, "garage.db")
        db.DOC_DIR = os.path.join(cls.tmp, "documents")
        epc.EPC_DIR = os.path.join(cls.tmp, "epc")
        epc.EPC_DB = os.path.join(epc.EPC_DIR, "epc.db")
        epc.FILES_DIR = os.path.join(epc.EPC_DIR, "files")
        server.SETTINGS_PATH = os.path.join(cls.tmp, "settings.json")
        db.init()
        epc_api.init()
        app.config["TESTING"] = True
        cls.c = app.test_client()
        cls.car = cls.c.post("/api/cars", json={"name": "DEMO-SEDAN"}).get_json()["id"]
        cls.other = cls.c.post("/api/cars", json={"name": "DEMO-TRUCK"}).get_json()["id"]

    @classmethod
    def tearDownClass(cls):
        db.connect().close()
        db._local.conn = None
        epc.close()
        (db.DATA_DIR, db.DB_PATH, db.DOC_DIR, epc.EPC_DIR, epc.EPC_DB, epc.FILES_DIR, server.SETTINGS_PATH) = cls.saved
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def part(self, **kw):
        return self.c.post("/api/parts", json={"car_id": self.car, "name": "Part", **kw}).get_json()["id"]

    def test_default_tags_and_seeding_from_categories(self):
        names = [t["name"] for t in self.c.get("/api/tags").get_json()]
        for t in ("Engine", "Transmission", "Drivetrain", "Suspension", "Interior"):
            self.assertIn(t, names)
        conn = db.connect()
        a = self.part(name="Brake pads", category="Brake & Wheel Hub")
        b = self.part(name="Clutch release bearing", category="Transmission (Manual)")
        c = self.part(name="Third brake light lens", category="Body & Lamp Assembly")
        d = self.part(name="Odd thing", category="Widgets")
        part_media.seed_tags(conn)
        conn.commit()
        get = lambda pid: self.c.get(f"/api/parts/{pid}").get_json()["tags"]  # noqa: E731
        self.assertEqual(get(a), ["Brakes"])
        self.assertEqual(sorted(get(b)), ["Drivetrain", "Transmission"])
        self.assertEqual(sorted(get(c)), ["Body", "Lighting"])
        self.assertEqual(get(d), ["Widgets"])  # an unknown category becomes its own tag

    def test_tags_filter_and_manage(self):
        p1 = self.part(name="Shock absorber", tags=["Suspension"])
        p2 = self.part(name="Seat cover", tags="Interior, My Project")
        p3 = self.c.post("/api/parts", json={"car_id": self.other, "name": "Strut mount", "tags": ["suspension"]}).get_json()["id"]
        ids = lambda q: sorted(p["id"] for p in self.c.get("/api/parts?" + q).get_json())  # noqa: E731
        self.assertEqual(ids("tag=Suspension"), sorted([p1, p3]))
        self.assertEqual(ids(f"tag=Suspension&car_id={self.car}"), [p1])
        self.assertEqual(ids("tag=Interior,Suspension&q=seat"), [p2])
        listed = next(p for p in self.c.get("/api/parts?tag=My%20Project").get_json() if p["id"] == p2)
        self.assertEqual(listed["tags"], ["Interior", "My Project"])
        # add / remove on one part
        self.c.put(f"/api/parts/{p1}/tags", json={"add": ["Brakes"], "remove": ["Suspension"]})
        self.assertEqual(self.c.get(f"/api/parts/{p1}").get_json()["tags"], ["Brakes"])
        # counts per vehicle, rename, merge, delete
        tags = {t["name"]: t for t in self.c.get(f"/api/tags?car_id={self.other}").get_json()}
        self.assertEqual(tags["Suspension"]["parts"], 1)
        mp = tags["My Project"]["id"]
        self.c.put(f"/api/tags/{mp}", json={"name": "Weekend job"})
        self.assertEqual(self.c.get(f"/api/parts/{p2}").get_json()["tags"], ["Interior", "Weekend job"])
        r = self.c.put(f"/api/tags/{mp}", json={"name": "interior"}).get_json()  # onto an existing tag: merged
        self.assertIn("merged_into", r)
        self.assertEqual(self.c.get(f"/api/parts/{p2}").get_json()["tags"], ["Interior"])
        self.c.delete(f"/api/tags/{r['merged_into']}")
        self.assertEqual(self.c.get(f"/api/parts/{p2}").get_json()["tags"], [])

    def test_photo_upload_main_delete_and_part_delete(self):
        pid = self.part(name="Thermostat")
        r = self.c.post(f"/api/parts/{pid}/photos", data={"photo": (io.BytesIO(png((0, 0, 0, 0))), "t.png")},
                        content_type="multipart/form-data").get_json()
        self.assertEqual(len(r["photos"]), 1)
        first = r["photos"][0]
        f = self.c.get(first["url"].replace("part-photos", "/part-photos"))
        self.assertEqual(f.mimetype, "image/jpeg")
        from PIL import Image
        self.assertEqual(Image.open(io.BytesIO(f.data)).getpixel((1, 1)), (255, 255, 255))  # transparent -> white
        f.close()
        r = self.c.post(f"/api/parts/{pid}/photos", data={"photo": (io.BytesIO(png()), "b.png")},
                        content_type="multipart/form-data").get_json()
        second = r["photos"][1]
        listed = next(p for p in self.c.get(f"/api/parts?car_id={self.car}").get_json() if p["id"] == pid)
        self.assertEqual((listed["photo"], listed["photo_count"]), (first["url"], 2))
        r = self.c.post(f"/api/part-photos/{second['id']}/main").get_json()
        self.assertEqual(r["photos"][0]["id"], second["id"])
        self.c.delete(f"/api/part-photos/{second['id']}")
        self.assertFalse(os.path.exists(os.path.join(part_media.photo_dir(), second["filename"])))
        self.assertEqual(self.c.post(f"/api/parts/{pid}/photos", data={"photo": (io.BytesIO(b"not an image"), "x.jpg")},
                                     content_type="multipart/form-data").status_code, 400)
        self.c.delete(f"/api/parts/{pid}")
        self.assertFalse(os.path.exists(os.path.join(part_media.photo_dir(), first["filename"])))
        self.assertIsNone(db.row("SELECT 1 AS x FROM part_photos WHERE part_id=?", (pid,)))

    def test_photo_from_web_address(self):
        pid = self.part(name="Water pump")
        for bad in ("http://127.0.0.1/x.png", "http://10.0.0.5/x.png", "ftp://example.com/x.png", "file:///etc/passwd"):
            self.assertEqual(self.c.post(f"/api/parts/{pid}/photos", json={"url": bad}).status_code, 400, bad)

        class Resp(io.BytesIO):
            headers = {"Content-Type": "image/png"}
            def __enter__(self): return self
            def __exit__(self, *a): return False

        with mock.patch.object(part_media, "check_public"), \
                mock.patch("urllib.request.OpenerDirector.open", side_effect=lambda *a, **k: Resp(png())):
            r = self.c.post(f"/api/parts/{pid}/photos", json={"url": "https://img.example.com/pump.png",
                                                               "page_url": "https://shop.example.com/pump"}).get_json()
            ph = r["photos"][0]
            self.assertEqual((ph["source"], ph["source_url"], ph["page_url"]), ("web", "https://img.example.com/pump.png", "https://shop.example.com/pump"))
            # a photo taken by hand goes first; replace=true swaps out web pictures only
            self.c.post(f"/api/parts/{pid}/photos", data={"photo": (io.BytesIO(png()), "mine.png")}, content_type="multipart/form-data")
            r = self.c.post(f"/api/parts/{pid}/photos", json={"url": "https://img.example.com/b.png", "replace": True}).get_json()
        self.assertEqual([p["source"] for p in r["photos"]], ["own", "web"])
        self.assertEqual(r["photos"][1]["source_url"], "https://img.example.com/b.png")

    def test_similar_part_pictures_stay_behind_better_ones(self):
        pid = self.part(name="Valve cover gasket set")

        class Resp(io.BytesIO):
            headers = {"Content-Type": "image/png"}
            def __enter__(self): return self
            def __exit__(self, *a): return False

        with mock.patch.object(part_media, "check_public"), \
                mock.patch("urllib.request.OpenerDirector.open", side_effect=lambda *a, **k: Resp(png())):
            post = lambda **kw: self.c.post(f"/api/parts/{pid}/photos", json={"url": "https://img.example.com/x.png", **kw}).get_json()  # noqa: E731
            r = post(similar=True)
            self.assertEqual([p["source"] for p in r["photos"]], ["similar"])  # alone: it's the main photo
            r = post()  # the exact part found later goes in front
            self.assertEqual([p["source"] for p in r["photos"]], ["web", "similar"])
            r = post(similar=True)  # another stand-in stays behind it
            self.assertEqual([p["source"] for p in r["photos"]], ["web", "similar", "similar"])
            r = post(replace=True)  # replace clears earlier web and similar pictures
            self.assertEqual([p["source"] for p in r["photos"]], ["web"])

    def test_adopt_part_photo_documents(self):
        a = self.part(name="Belt (A/C)")
        b = self.part(name="Belt (Power Steering)")
        k = self.part(name="Headlight Adjuster Rebuild Kit (DEMO)")
        loose = self.c.post("/api/parts", json={"name": "Spark plug socket"}).get_json()["id"]  # unassigned

        def doc(title, car):
            os.makedirs(db.DOC_DIR, exist_ok=True)
            fn = f"d{abs(hash(title)) % 10**8}.png"
            with open(os.path.join(db.DOC_DIR, fn), "wb") as f:
                f.write(png())
            return db.execute("INSERT INTO documents (car_id, kind, title, filename, original_name, size) VALUES (?,?,?,?,?,?)",
                              (car, "Part photo", title, fn, "IMG.jpg", 1)).lastrowid
        d1 = doc("Belt (A/C), Belt (Power Steering)", self.car)
        d2 = doc("Headlight Adjuster Rebuild Kit (DEMO) (photo 2)", self.car)
        d3 = doc("Spark plug socket", self.car)
        d4 = doc("Belt (A/C), Something unknown", self.car)
        dry = self.c.post("/api/parts/photos/adopt-documents?dry_run=1").get_json()
        self.assertEqual(sorted(e["document"] for e in dry["moved"]), sorted([d1, d2, d3]))
        self.assertIsNone(db.row("SELECT 1 AS x FROM part_photos WHERE part_id=?", (a,)))  # dry run changes nothing
        r = self.c.post("/api/parts/photos/adopt-documents").get_json()
        self.assertEqual([e["document"] for e in r["left"]], [d4])
        self.assertEqual(r["left"][0]["not_found"], ["Something unknown"])
        for pid in (a, b, k, loose):
            self.assertEqual(len(self.c.get(f"/api/parts/{pid}/photos").get_json()), 1, pid)
        kinds = [d["id"] for d in self.c.get("/api/documents").get_json()]
        self.assertNotIn(d1, kinds)
        self.assertIn(d4, kinds)
        self.assertNotIn("Part photo", self.c.get("/api/refdata").get_json()["doc_kinds"])

    def test_a_split_part_keeps_its_tags_and_photos_and_gives_them_back(self):
        cid = self.c.post("/api/cars", json={"name": "DEMO-SPLIT", "mileage": 1000}).get_json()["id"]
        pid = self.c.post("/api/parts", json={"name": "Widget", "car_id": cid, "qty": 4, "status": "On hand",
                                              "tags": ["Axles A"]}).get_json()["id"]
        def photo(i, color):
            r = self.c.post(f"/api/parts/{i}/photos", data={"photo": (io.BytesIO(png(color)), "a.png")}, content_type="multipart/form-data")
            self.assertEqual(r.status_code, 200)
        photo(pid, (10, 200, 10, 255))
        files = set(os.listdir(part_media.photo_dir()))
        sid = self.c.post(f"/api/cars/{cid}/services", json={"title": "Front end", "parts": [{"id": pid, "qty": 1}]}).get_json()["id"]
        used = next(p for p in self.c.get(f"/api/parts?car_id={cid}").get_json() if p["id"] != pid)
        self.assertEqual((used["qty"], used["status"], used["tags"], used["photo_count"]), (1, "Installed", ["Axles A"], 1))
        photo(used["id"], (10, 10, 200, 255))  # one taken after it went in
        self.c.put(f"/api/parts/{used['id']}/tags", json={"add": ["Axles B"]})
        self.c.delete(f"/api/services/{sid}")  # not installed after all: back with the rest
        p, = self.c.get(f"/api/parts?car_id={cid}").get_json()
        self.assertEqual((p["id"], p["qty"], sorted(p["tags"]), p["photo_count"]), (pid, 4, ["Axles A", "Axles B"], 2))
        for ph in self.c.get(f"/api/parts/{pid}").get_json()["photos"]:
            with self.c.get("/" + ph["url"]) as r:
                self.assertEqual(r.status_code, 200)
        self.assertEqual(len(set(os.listdir(part_media.photo_dir())) - files), 1)  # the duplicate's file is gone

    def test_search_and_export_know_tags(self):
        cid = self.c.post("/api/cars", json={"name": "DEMO-TAGSEARCH"}).get_json()["id"]
        self.c.post("/api/parts", json={"name": "Widget", "car_id": cid, "tags": ["Axles A", "Axles B"]})
        self.assertEqual(len(self.c.get(f"/api/parts?car_id={cid}&q=axles").get_json()), 1)
        self.assertEqual(self.c.get(f"/api/parts?car_id={cid}&q=gearbox").get_json(), [])
        text = self.c.get(f"/api/export/parts.csv?car_id={cid}").get_data(as_text=True)
        self.assertIn("Tags", text)
        self.assertIn('Axles A, Axles B"', text)
        for path in ("/api/documents?car_id=abc", "/api/parts?car_id=abc", "/api/tags?car_id=abc", "/api/export/parts.csv?car_id=abc"):
            self.assertEqual(self.c.get(path).status_code, 400, path)


if __name__ == "__main__":
    unittest.main()
