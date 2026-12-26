"""Offline service tests using fake browser pages and no network access.

They cover purchase safety rules, duplicate prevention, expiry, and cancellation behavior."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path

from storage import Storage
from alsa.services import AlsaService
from errors import AlsaError

DATOS = {"nombre": "Ana", "apellidos": "Prueba Test", "documento": "12345678Z",
         "email": "a@example.com", "telefono": "600000000"}


class FakePage:
    def __init__(self, html="Gracias por su compra \"localizador\":\"XYZ789\""):
        self.html, self.llamadas, self.cerrada = html, [], False

    async def evaluate(self, js, args=None):
        self.llamadas.append(("evaluate", args))

    async def wait_for_url(self, *a, **k):
        self.llamadas.append(("wait_for_url",))

    async def wait_for_load_state(self, *a, **k):
        pass

    async def content(self):
        return self.html

    async def goto(self, url, **k):
        self.llamadas.append(("goto", url))

    async def close(self):
        self.cerrada = True


class PurchaseFailurePage(FakePage):
    async def wait_for_url(self, *a, **k):
        raise TimeoutError("navegacion de compra agotada")


class FakeBrowser:
    async def close_page(self, page):
        await page.close()


def run_async(c):
    return asyncio.run(c)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        (Path(self.tmp.name) / "datos.json").write_text(json.dumps(DATOS))
        self.s = AlsaService(FakeBrowser(), Storage(Path(self.tmp.name)))

    def tearDown(self):
        self.tmp.cleanup()

    def pendiente(self, total, clave="k|k|f|h", creado=None, html=None):
        pag = FakePage(html) if html else FakePage()
        res = {"id_compra": "p1", "ruta": "Cáceres -> Mérida", "fecha": "30/10/2026", "salida": "18:15",
               "llegada": "19:20", "total_a_pagar_eur": total}
        self.s._pendientes["p1"] = {"tipo": "compra", "page": pag, "token": "T", "clave": clave,
                                    "resumen": res, "datos": DATOS, "creado": creado or time.time()}
        return pag

    def test_successful_purchase_is_recorded(self):
        pag = self.pendiente(0.0)
        r = run_async(self.s.confirm_purchase("p1"))
        self.assertEqual((r["comprado"], r["localizador"]), (True, "XYZ789"))
        self.assertIn("k|k|f|h", self.s.storage.read_purchase_history())
        self.assertEqual(self.s.storage.read_tickets()[0]["localizador"], "XYZ789")
        self.assertTrue(pag.cerrada)
        self.assertIsNone(self.s.pending_summary("p1"))
        # The payment POST includes a processPaymentData body.
        envio = next(a for n, *a in pag.llamadas if n == "evaluate")[0]
        self.assertIn("ProcessPaymentAction", envio[0])
        self.assertEqual(json.loads(envio[1])["contactData"]["email"], "a@example.com")

    def test_purchase_blocked_for_nonzero_total(self):
        for total in (5.5, None):
            pag = self.pendiente(total)
            with self.assertRaises(AlsaError):
                run_async(self.s.confirm_purchase("p1"))
            self.assertEqual(pag.llamadas, [])  # Nothing was submitted.

    def test_duplicate_purchase_is_blocked(self):
        self.s.storage.record_purchase("k|k|f|h")
        pag = self.pendiente(0.0)
        with self.assertRaises(AlsaError):
            run_async(self.s.confirm_purchase("p1"))
        self.assertEqual(pag.llamadas, [])

    def test_expired_or_missing_proposal(self):
        self.pendiente(0.0, creado=time.time() - 13 * 60)
        with self.assertRaises(AlsaError):
            run_async(self.s.confirm_purchase("p1"))
        with self.assertRaises(AlsaError):
            run_async(self.s.confirm_purchase("nope"))

    def test_operation_types_are_not_mixed(self):
        self.pendiente(0.0)
        self.assertIsNone(self.s.pending_summary("p1", "anulacion"))
        with self.assertRaises(AlsaError):
            run_async(self.s.confirm_cancellation("p1"))

    def test_unconfirmed_purchase_is_not_recorded(self):
        self.pendiente(0.0, html="<p>error</p>")
        r = run_async(self.s.confirm_purchase("p1"))
        self.assertFalse(r["comprado"])
        self.assertEqual(self.s.storage.read_purchase_history(), [])

    def test_purchase_confirmation_error_closes_page(self):
        pag = PurchaseFailurePage()
        self.pendiente(0.0)
        self.s._pendientes["p1"]["page"] = pag
        with self.assertRaises(TimeoutError):
            run_async(self.s.confirm_purchase("p1"))
        self.assertTrue(pag.cerrada)
        self.assertIsNone(self.s.pending_summary("p1"))

    def test_successful_cancellation_marks_ticket(self):
        self.s.storage.record_purchase("caceres|merida|30/10/2026|18:15")
        self.s.storage.save_ticket({"localizador": "L1", "ruta": "Cáceres -> Mérida",
                                        "fecha": "30/10/2026", "salida": "18:15"})
        pag = FakePage("<p>La anulación ha finalizado con éxito</p>")
        res = {"id_anulacion": "a1", "localizador": "L1", "trayecto": "x", "fecha": "f", "hora": "h",
               "importe_a_devolver_eur": 3.0}
        self.s._pendientes["a1"] = {"tipo": "anulacion", "page": pag, "url_final": "https://x/y",
                                    "resumen": res, "creado": time.time()}
        r = run_async(self.s.confirm_cancellation("a1"))
        self.assertTrue(r["anulado"])
        self.assertEqual(self.s.storage.read_purchase_history(), [])


if __name__ == "__main__":
    unittest.main()


