import tempfile
import unittest
from pathlib import Path

from storage import Storage, load_data, journey_key
from alsa.policy import PurchasePolicy
from alsa.protocol.stations import StationCatalog, normalize_station_name
from cli.config import Config
from errors import AlsaError


class PolicyTests(unittest.TestCase):
    def test_defaults(self):
        p = PurchasePolicy()
        self.assertEqual(p.evaluate_purchase(0.0, False), (True, None))
        self.assertFalse(p.evaluate_purchase(5.5, False)[0])
        self.assertIn("0,00", p.evaluate_purchase(5.5, False)[1])
        self.assertFalse(p.evaluate_purchase(None, False)[0])
        self.assertEqual(p.evaluate_purchase(0.0, True), (False, None))

    def test_alternative_policies(self):
        self.assertTrue(PurchasePolicy(solo_gratis=False).evaluate_purchase(5.5, False)[0])
        self.assertTrue(PurchasePolicy(evitar_duplicados=False).evaluate_purchase(0.0, True)[0])


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.a = Storage(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_purchase_history_and_tickets(self):
        self.assertEqual(self.a.read_purchase_history(), [])
        k = journey_key("Cáceres", "Mérida", "30/10/2026", "18:15")
        self.assertEqual(k, "caceres|merida|30/10/2026|18:15")
        self.a.record_purchase(k)
        self.a.save_ticket({"localizador": "L1", "ruta": "Cáceres -> Mérida", "fecha": "30/10/2026", "salida": "18:15"})
        self.assertIn(k, self.a.read_purchase_history())
        self.a.mark_canceled("L1")
        self.assertTrue(self.a.read_tickets()[0]["anulado"])
        self.assertNotIn(k, self.a.read_purchase_history())  # The journey can be purchased again.

    def test_cookie_storage(self):
        cs = [{"name": "a", "domain": ".alsa.es", "expires": -1},
              {"name": "b", "domain": ".alsa.es", "expires": 1},          # Expired cookie.
              {"name": "c", "domain": ".otro.com", "expires": -1}]
        self.a.save_cookies(cs)
        self.assertEqual([c["name"] for c in self.a.load_cookies()], ["a"])

    def test_load_personal_data(self):
        ruta = Path(self.tmp.name) / "datos.json"
        with self.assertRaises(AlsaError):
            load_data(ruta)
        ruta.write_text('{"nombre":"RELLENA","apellidos":"x","documento":"x","email":"x","telefono":"x"}')
        with self.assertRaises(AlsaError):
            load_data(ruta)


class ConsistentKeysTests(unittest.TestCase):
    def test_storage_and_catalog_normalize_names_equally(self):
        # Storage intentionally has its own normalizer; this test keeps the two implementations aligned.
        for s in ("Cáceres", " MÉRIDA ", "Moraleja"):
            self.assertEqual(journey_key(s, s, "f", "h"), f"{normalize_station_name(s)}|{normalize_station_name(s)}|f|h")


class ConfigTest(unittest.TestCase):
    def test_environment_config(self):
        c = Config.from_environment({"ALSA_DATA_DIR": "/x", "ALSA_TRAFFIC": "1", "OPENROUTER_API_KEY": "k",
                                  "ALSA_HEADLESS": "0", "ALSA_LOGIN_IDENTIFIER": "usuario",
                                  "ALSA_LOGIN_PASSWORD": "secreto"})
        self.assertEqual(c.data_dir, Path("/x"))
        self.assertEqual(c.traffic, Path("/x/traffic.jsonl"))
        self.assertEqual((c.llm_api_key, c.headless, c.traffic_bodies), ("k", False, False))
        self.assertEqual((c.alsa_login_identifier, c.alsa_login_password), ("usuario", "secreto"))
        self.assertIsNone(Config.from_environment({}).traffic)


class StationCatalogTests(unittest.TestCase):
    def test_resolve_station(self):
        c = StationCatalog()
        self.assertEqual(c.resolve(" CACERES "), ("337", "Cáceres"))
        self.assertEqual(c.resolve("Mérida")[0], "630")
        with self.assertRaises(AlsaError):
            c.resolve("Narnia")


if __name__ == "__main__":
    unittest.main()



