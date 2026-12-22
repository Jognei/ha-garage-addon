"""The MCP agent endpoint (/mcp) and the catalog feature switch."""
import datetime as dt
import json
import os
import shutil
import tempfile
import unittest

os.environ.setdefault("PARTS_CATALOG_DATA", tempfile.mkdtemp())

from app import db, epc, epc_api, server  # noqa: E402
from app.server import app  # noqa: E402


class McpTest(unittest.TestCase):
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
        cls.car = cls.c.post("/api/cars", json={"name": "Blue Wagon", "mileage": "100,000"}).get_json()["id"]
        cls.c.post(f"/api/cars/{cls.car}/schedules", json={"items": [
            {"title": "Engine oil & filter", "interval_miles": 5000, "interval_months": 12,
             "last_date": (dt.date.today() - dt.timedelta(days=30)).isoformat(), "last_mileage": 95400}]})

    @classmethod
    def tearDownClass(cls):
        db.connect().close()
        db._local.conn = None
        epc.close()
        (db.DATA_DIR, db.DB_PATH, db.DOC_DIR, epc.EPC_DIR, epc.EPC_DB, epc.FILES_DIR, server.SETTINGS_PATH) = cls.saved
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def rpc(self, method, params=None, key=None, mid=1):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if mid is not None:
            msg["id"] = mid
        return self.c.post("/mcp", json=msg, headers={"Authorization": f"Bearer {key or self.key}"})

    def tool(self, name, **args):
        r = self.rpc("tools/call", {"name": name, "arguments": args}).get_json()["result"]
        text = r["content"][0]["text"]
        return (text if r["isError"] else json.loads(text)), r["isError"]

    def setUp(self):
        self.key = self.c.get("/api/settings").get_json()["settings"]["agent_key"]
        if not self.key:
            self.c.put("/api/settings", json={"agent_key": "new"})
            self.key = self.c.get("/api/settings").get_json()["settings"]["agent_key"]

    def test_auth(self):
        self.assertEqual(self.c.post("/mcp", json={}).status_code, 401)
        self.assertEqual(self.rpc("ping", key="wrong").status_code, 401)
        self.c.put("/api/settings", json={"agent_key": None})
        self.assertEqual(self.c.post("/mcp", json={}, headers={"Authorization": "Bearer x"}).status_code, 403)
        self.c.put("/api/settings", json={"agent_key": "new"})
        new = self.c.get("/api/settings").get_json()["settings"]["agent_key"]
        self.assertEqual(self.rpc("ping", key=self.key).status_code, 401)  # old key no longer works
        self.assertEqual(self.rpc("ping", key=new).status_code, 200)

    def test_protocol(self):
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18"}).get_json()["result"]
        self.assertEqual(init["serverInfo"]["name"], "garage")
        unknown = self.rpc("initialize", {"protocolVersion": "1999-01-01"}).get_json()["result"]
        self.assertEqual(unknown["protocolVersion"], "2025-06-18")  # a version it doesn't know gets the one it speaks
        self.assertIn("tools", init["capabilities"])
        self.assertEqual(self.rpc("notifications/initialized", mid=None).status_code, 202)
        names = [t["name"] for t in self.rpc("tools/list").get_json()["result"]["tools"]]
        for n in ("list_vehicles", "whats_due", "log_service", "update_mileage", "add_parts", "update_part"):
            self.assertIn(n, names)
        self.assertIn("error", self.rpc("nope").get_json())

    def test_tools_flow(self):
        vs, err = self.tool("list_vehicles")
        self.assertFalse(err)
        self.assertEqual(vs[0]["name"], "Blue Wagon")
        due, _ = self.tool("whats_due", vehicle="wagon")
        self.assertEqual(due[0]["due"][0]["title"], "Engine oil & filter")  # 400 mi left: due soon
        r, _ = self.tool("update_mileage", vehicle="Blue", mileage=100200)
        self.assertEqual(r["odometer"], 100200)
        r, _ = self.tool("update_mileage", vehicle="Blue", mileage=90000)
        self.assertEqual(r["odometer"], 100200)
        self.assertIn("correct=true", r["note"])
        added, _ = self.tool("add_parts", vehicle=str(self.car), items=[
            {"name": "Oil filter", "part_number": "11427953129", "status": "On hand", "price": 9.5}])
        pid = added["part_ids"][0]
        parts, _ = self.tool("list_parts", search="11427953129")
        self.assertEqual(parts[0]["id"], pid)
        logged, _ = self.tool("log_service", vehicle="wagon", title="Oil change", mileage=100300,
                              schedules=["oil"], part_ids=[pid])
        self.assertEqual(logged["schedules_reset"], 1)
        part, _ = self.tool("update_part", part_id=pid, notes="Mann")
        self.assertEqual((part["status"], part["installed_mileage"], part["notes"]), ("Installed", 100300, "Mann"))
        hist, _ = self.tool("list_services", vehicle="wagon")
        self.assertEqual(hist[0]["title"], "Oil change")
        sched, _ = self.tool("add_schedule", vehicle="wagon", title="Spark plugs", interval_miles=60000)
        self.assertTrue(sched["ids"])
        self.tool("set_vehicle_notes", vehicle="wagon", notes="Bought used")
        r, _ = self.tool("set_vehicle_notes", vehicle="wagon", notes="New clutch", append=True)
        self.assertEqual(r["notes"], "Bought used\nNew clutch")
        self.assertEqual(self.tool("get_vehicle", vehicle="wagon")[0]["notes"], "Bought used\nNew clutch")

    def test_agents_record_a_purchase(self):
        day = lambda n: (dt.date.today() - dt.timedelta(days=n)).isoformat()
        cid = self.c.post("/api/cars", json={"name": "Green Coupe", "mileage": 9000}).get_json()["id"]
        r, bad = self.tool("set_purchase", vehicle="coupe", date=day(100), mileage=8000, seller="A neighbor", own_miles=True)
        self.assertFalse(bad, r)
        self.assertEqual((r["mileage"], r["since_purchase"]["miles"]), (8000, 1000))
        r, _ = self.tool("set_purchase", vehicle="coupe", price=4000)
        self.assertEqual((r["price"], r["date"], r["seller"]), (4000, day(100), "A neighbor"))
        self.assertTrue(self.tool("set_purchase", vehicle="coupe", mileage=9500)[1])

    def test_log_service_mileage_defaults_to_the_odometer_only_for_today(self):
        cid = self.c.post("/api/cars", json={"name": "Grey Hatchback", "mileage": 42000}).get_json()["id"]
        for date, used in ((None, 42000), (dt.date.today().isoformat(), 42000), ("2025-03-01", None)):
            logged, err = self.tool("log_service", vehicle="hatchback", title="Wash", **({"date": date} if date else {}))
            self.assertFalse(err, logged)
            self.assertEqual(logged["mileage"], used, date)
            svc = next(s for s in self.c.get(f"/api/cars/{cid}/services").get_json() if s["id"] == logged["logged"]["id"])
            self.assertEqual(svc["mileage"], used, date)

    def test_tool_errors(self):
        msg, err = self.tool("get_vehicle", vehicle="nonexistent")
        self.assertTrue(err)
        self.assertIn("No vehicle matches", msg)
        msg, err = self.tool("get_vehicle")
        self.assertTrue(err)

    def test_log_service_checks_before_logging(self):
        car = self.c.post("/api/cars", json={"name": "Red Coupe", "mileage": 40000}).get_json()["id"]
        self.c.post(f"/api/cars/{car}/schedules", json={"items": [
            {"title": "Manual transmission fluid", "interval_miles": 60000},
            {"title": "Automatic transmission fluid & filter", "interval_miles": 60000},
            {"title": "Spark plugs", "interval_miles": 30000}]})
        msg, err = self.tool("log_service", vehicle="Red Coupe", title="Fluid", schedules=["transmission fluid"])
        self.assertTrue(err)
        self.assertIn("Automatic transmission fluid & filter, Manual transmission fluid", msg)
        for ids in (["abc"], [999999]):
            msg, err = self.tool("log_service", vehicle="Red Coupe", title="Fluid", part_ids=ids)
            self.assertTrue(err, ids)
        self.assertEqual(self.c.get(f"/api/cars/{car}/services").get_json(), [])  # nothing logged, so a retry can't double it
        r, _ = self.tool("log_service", vehicle="Red Coupe", title="Plugs", schedules=["spark"])
        self.assertEqual((r["schedules_reset"], r["schedules_reset_titles"]), (1, ["Spark plugs"]))

    def test_agents_see_every_schedule_by_urgency(self):
        car = self.c.post("/api/cars", json={"name": "Grey Van", "mileage": 50000}).get_json()["id"]
        snooze = (dt.date.today() + dt.timedelta(days=30)).isoformat()
        ids = self.c.post(f"/api/cars/{car}/schedules", json={"items": [
            {"title": "Wipers", "interval_months": 12},                                    # never done
            {"title": "Coolant", "interval_miles": 30000, "last_mileage": 45000},          # ok, 25,000 of 30,000 left
            {"title": "Tires", "interval_miles": 10000, "last_mileage": 48000},            # ok, 8,000 of 10,000 left
            {"title": "Brakes", "interval_miles": 10000, "last_mileage": 30000, "snoozed_until": snooze},
            {"title": "Oil", "interval_miles": 5000, "last_mileage": 40000}]}).get_json()["ids"]
        self.c.post(f"/api/cars/{car}/schedules/order", json={"ids": [ids[1], ids[2]]})
        try:
            self.c.put("/api/settings", json={"card": {"upcoming_rows": 0, "hide_ok": True}})
            vs, _ = self.tool("list_vehicles")
            nxt = next(v["next"] for v in vs if v["id"] == car)
            self.assertEqual([u["title"] for u in nxt], ["Oil", "Tires", "Coolant", "Brakes", "Wipers"])
            self.assertEqual(nxt[3]["snoozed_until"], snooze)
        finally:
            self.c.put("/api/settings", json={"card": dict(server.CARD_DEFAULTS)})
        due, _ = self.tool("whats_due", vehicle="Grey Van")
        self.assertEqual(due[0]["dismissed"], [{"title": "Brakes", "snoozed_until": snooze}])

    def test_hidden_vehicles(self):
        sold = self.c.post("/api/cars", json={"name": "Sold Roadster"}).get_json()["id"]
        kept = self.c.post("/api/cars", json={"name": "Green Roadster"}).get_json()["id"]
        self.c.put(f"/api/cars/{sold}", json={"archived": True})
        hidden = {v["name"]: v["hidden"] for v in self.tool("list_vehicles")[0]}
        self.assertEqual((hidden["Sold Roadster"], hidden["Green Roadster"]), (True, False))
        self.assertNotIn("Sold Roadster", [v["vehicle"] for v in self.tool("whats_due")[0]])
        v, err = self.tool("get_vehicle", vehicle="roadster")
        self.assertFalse(err, v)
        self.assertEqual(v["id"], kept)

    def test_a_service_on_the_wrong_vehicle_can_be_deleted(self):
        car = self.c.post("/api/cars", json={"name": "Yellow Hatch", "mileage": 30000}).get_json()["id"]
        self.c.post(f"/api/cars/{car}/schedules", json={"items": [
            {"title": "Coolant", "interval_miles": 30000, "last_date": "2024-05-01", "last_mileage": 10000}]})
        logged, _ = self.tool("log_service", vehicle="Yellow Hatch", title="Coolant flush", date="2026-11-01", mileage=30000,
                              schedules=["coolant"])
        svc = self.tool("list_services", vehicle="Yellow Hatch")[0][0]
        self.assertEqual(svc["id"], logged["logged"]["id"])
        r, err = self.tool("delete_service", service_id=svc["id"])
        self.assertFalse(err, r)
        self.assertEqual(self.tool("list_services", vehicle="Yellow Hatch")[0], [])
        sched = self.tool("get_vehicle", vehicle="Yellow Hatch")[0]["upcoming"][0]
        self.assertEqual((sched["last_date"], sched["last_mileage"]), ("2024-05-01", 10000))

    def test_a_logged_service_can_be_corrected(self):
        car = self.c.post("/api/cars", json={"name": "White Sedan", "mileage": 60000}).get_json()["id"]
        sched = self.c.post(f"/api/cars/{car}/schedules", json={"title": "Brake fluid", "interval_months": 24}).get_json()["ids"][0]
        part = self.c.post("/api/parts", json={"car_id": car, "name": "DOT 4 fluid", "status": "On hand"}).get_json()["id"]
        logged, _ = self.tool("log_service", vehicle="White Sedan", title="Brake fluid", date="2026-11-01", mileage=60500,
                              cost=25, notes="ATE Typ 200", schedules=["brake fluid"], part_ids=[part])
        r, err = self.tool("update_service", service_id=logged["logged"]["id"], date="2026-10-28", mileage=60050)
        self.assertFalse(err, r)
        svc = self.tool("list_services", vehicle="White Sedan")[0][0]
        self.assertEqual((svc["date"], svc["mileage"], svc["title"], svc["cost"], svc["notes"]),
                         ("2026-10-28", 60050, "Brake fluid", 25, "ATE Typ 200"))
        self.assertEqual((svc["schedule_ids"], [p["id"] for p in svc["parts"]]), ([sched], [part]))

    def test_a_schedule_can_be_changed(self):
        car = self.c.post("/api/cars", json={"name": "Black Pickup", "mileage": 80000}).get_json()["id"]
        front, _ = self.c.post(f"/api/cars/{car}/schedules", json={"items": [
            {"title": "Front differential fluid", "interval_miles": 30000, "last_mileage": 70000},
            {"title": "Rear differential fluid", "interval_miles": 30000, "last_mileage": 70000}]}).get_json()["ids"]
        msg, err = self.tool("update_schedule", vehicle="Black Pickup", schedule="differential", interval_miles=50000)
        self.assertTrue(err)
        self.assertIn("Front differential fluid, Rear differential fluid", msg)
        self.assertTrue(self.tool("update_schedule", vehicle="Black Pickup", schedule="wipers", interval_months=12)[1])
        r, err = self.tool("update_schedule", vehicle="Black Pickup", schedule="rear differential fluid", interval_miles=50000,
                           notes="75W-90")
        self.assertFalse(err, r)
        self.assertEqual((r["title"], r["due_mileage"], r["notes"]), ("Rear differential fluid", 120000, "75W-90"))
        r, _ = self.tool("update_schedule", vehicle="Black Pickup", schedule=str(front), title="Front diff fluid", last_mileage=75000)
        self.assertEqual((r["title"], r["due_mileage"]), ("Front diff fluid", 105000))  # still every 30,000

    def test_a_part_can_be_moved_to_another_vehicle(self):
        self.c.post("/api/cars", json={"name": "Orange Estate"})
        kombi = self.c.post("/api/cars", json={"name": "Purple Kombi"}).get_json()["id"]
        pid = self.tool("add_parts", vehicle="Orange Estate", items=[{"name": "Roof rack"}])[0]["part_ids"][0]
        part, err = self.tool("update_part", part_id=pid, vehicle="Purple Kombi")
        self.assertFalse(err, part)
        self.assertEqual((part["car_id"], part["car"]), (kombi, "Purple Kombi"))

    def test_agents_tag_parts_and_set_photos(self):
        self.c.post("/api/cars", json={"name": "Teal Coupe"})
        r, err = self.tool("add_parts", vehicle="Teal Coupe", items=[{"name": "Clutch disc", "tags": ["Drivetrain"]},
                                                                      {"name": "Floor mat"}])
        a, b = r["part_ids"]
        self.assertFalse(err, r)
        r, err = self.tool("tag_parts", part_ids=[a, b], add=["Teal project"], remove=["Drivetrain"])
        self.assertFalse(err, r)
        self.assertEqual([x["tags"] for x in r], [["Teal project"], ["Teal project"]])
        self.assertIn("No part with id", self.tool("tag_parts", part_ids=[a, 99999], add=["X"])[0])
        listed, _ = self.tool("list_parts", vehicle="Teal Coupe", tag="Teal project")
        self.assertEqual(sorted(p["id"] for p in listed), sorted([a, b]))
        part, _ = self.tool("update_part", part_id=b, tags=["Interior"])
        self.assertEqual(part["tags"], ["Interior"])
        tags, _ = self.tool("list_tags", vehicle="Teal Coupe")
        self.assertEqual({t["name"]: t["parts"] for t in tags}["Interior"], 1)
        r, _ = self.tool("edit_tag", tag="teal project", rename_to="Coupe refresh")
        self.assertEqual(r["to"], "Coupe refresh")
        self.assertEqual(self.tool("get_part", part_id=a)[0]["tags"], ["Coupe refresh"])
        # photos: a private address is refused; a public one is downloaded and kept with the part
        self.assertTrue(self.tool("set_part_photo", part_id=a, image_url="http://127.0.0.1/x.png")[1])
        from io import BytesIO
        from unittest import mock
        from PIL import Image
        buf = BytesIO()
        Image.new("RGB", (8, 8), "blue").save(buf, "PNG")

        class Resp(BytesIO):
            headers = {"Content-Type": "image/png"}
            def __enter__(self): return self
            def __exit__(self, *x): return False
        from app import part_media
        with mock.patch.object(part_media, "check_public"), \
                mock.patch("urllib.request.OpenerDirector.open", side_effect=lambda *x, **k: Resp(buf.getvalue())):
            r, err = self.tool("set_part_photo", part_id=a, image_url="https://img.example.com/disc.png",
                               page_url="https://shop.example.com/disc")
        self.assertFalse(err, r)
        self.assertEqual(r["photos"][0]["source"], "web")
        self.assertEqual(self.tool("list_parts", vehicle="Teal Coupe", has_photo=True)[0][0]["id"], a)
        r, _ = self.tool("remove_part_photo", photo_id=r["photo_id"])
        self.assertEqual(r["photos_left"], 0)
        r, _ = self.tool("edit_tag", tag="Coupe refresh", delete=True)
        self.assertEqual(r["parts_untagged"], 1)

    def test_internal_calls_pass_allowlist(self):
        try:
            server.ALLOWED_CLIENTS = {"172.30.32.2"}
            r = self.c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                          "params": {"name": "list_vehicles", "arguments": {}}},
                            headers={"Authorization": f"Bearer {self.key}"}, environ_base={"REMOTE_ADDR": "172.30.32.2"})
            self.assertFalse(r.get_json()["result"]["isError"])
            self.assertEqual(self.c.get("/api/cars").status_code, 403)  # outsiders still blocked
        finally:
            server.ALLOWED_CLIENTS = set()

    def test_catalog_switch(self):
        self.assertFalse(self.c.get("/api/refdata").get_json()["features"]["catalog"])
        self.c.put("/api/settings", json={"catalog": True})
        self.assertTrue(self.c.get("/api/refdata").get_json()["features"]["catalog"])
        self.c.put("/api/settings", json={"catalog": False})


if __name__ == "__main__":
    unittest.main()
