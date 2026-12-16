import http.client
import json
import math
import time
import unittest
from unittest.mock import patch

from tm947sd.mobile import MobileServer, recent_points
from tm947sd.models import DeviceConfig, Ingredient, Snap, Snapshot
from tm947sd.process import Process


def publish(server):
    spec = DeviceConfig("tm01", "Bancada 01", "SIM1", names=("Panela", "Tanque", "Mistura", "Reserva"))
    ing = Ingredient("Cera", "Teste", 50, 60, 20, 65, 70)
    samples = {c: Snap(value, "°C", 1, 0, ing.name if value is not None else "", opened=c == 4)
               for c, value in enumerate((52.4, 67.3, 45.2, None), 1)}
    view = Snapshot(spec, samples, True, "não publicar", 3, 0, time.strftime("%H:%M:%S"))
    processes = {}
    for ch, sample in samples.items():
        p = processes[spec.id, ch] = Process()
        now = time.monotonic()
        if sample.value is not None:
            for age in range(60, 0, -1):
                v = sample.value - (age/60) * (0, 2, 8, -6)[ch] + .45*math.sin(age/4) + .12*math.sin(age)
                p.update(now-age, Snap(v, "°C", 1, 0, ing.name), ing)
        p.update(now, sample, ing if sample.ingredient else None)
        if ch == 1:
            p.lot = "A-012"
    server.publish([view], processes, True)


class MobileTests(unittest.TestCase):
    def setUp(self):
        self.server = MobileServer("127.0.0.1")
        self.addCleanup(self.server.close)

    def get(self, path, headers=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            conn.request("GET", path, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_access(self):
        auth = {"Authorization": "Bearer " + self.server.key}
        self.assertEqual(self.get("/api/live", auth)[0], 503)
        publish(self.server)
        self.assertEqual(self.get("/api/live")[0], 401)
        self.assertEqual(self.get("/api/live", {"Authorization": "Bearer invalid"})[0], 401)
        self.assertEqual(self.get("/api/live", dict(auth, Host="example.org"))[0], 403)
        self.assertEqual(self.get("/config.json", auth)[0], 404)
        self.assertNotIn(self.server.key.encode(), self.get("/")[1])
        status, body = self.get("/api/live", auth)
        self.assertEqual(status, 200)
        device = json.loads(body)["devices"][0]
        self.assertNotIn("port", device)
        self.assertNotIn("error", device)
        self.assertEqual(device["channels"][0]["value"], 52.4)
        self.assertEqual(device["channels"][3]["band"], "SEM_SENSOR")
        self.server.latest = (time.monotonic()-5, body)
        self.assertEqual(self.get("/api/live", auth)[0], 503)

    def test_bind(self):
        with self.assertRaises(ValueError):
            MobileServer("0.0.0.0")
        with self.assertRaises(ValueError):
            MobileServer("8.8.8.8")

    def test_sparkline(self):
        self.assertEqual(recent_points([]), [])
        self.assertEqual(recent_points([(0, 1), (66, 2), (68, 3)]), [2, None, 3])
        self.assertEqual(recent_points([(0, 2), (.2, None), (.5, 3), (1.1, 4)]), [2, None])

    def test_qr(self):
        import tkinter as tk
        from tm947sd.gui import Dashboard
        app = Dashboard.__new__(Dashboard)
        app.mobile_dialog = app.mobile = None
        try:
            app.root = tk.Tk()
        except tk.TclError as exc:
            if "display" in str(exc):
                self.skipTest(str(exc))
            raise
        app.root.withdraw()
        self.addCleanup(app.root.destroy)
        app.share = tk.Button(app.root)
        with patch("tm947sd.gui.interfaces", return_value=["127.0.0.1"]):
            app.mobile_settings()
        action = app.mobile_dialog.winfo_children()[-1].winfo_children()[0]
        action.invoke()
        self.addCleanup(lambda: app.mobile and app.mobile.close())
        self.assertTrue(app.mobile)
        self.assertEqual(action["text"], "Desativar")
        self.assertIsNotNone(app.mobile_dialog.winfo_children()[-2].image)
        key = app.mobile.key
        action.invoke()
        self.assertIsNone(app.mobile)
        action.invoke()
        self.assertNotEqual(key, app.mobile.key)
