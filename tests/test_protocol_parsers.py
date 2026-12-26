import json
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from alsa import parsers, protocol as P
from errors import AlsaError

FX = Path(__file__).parent / "fixtures"
leer = lambda n: (FX / n).read_text(encoding="utf-8")


class ProtocolTests(unittest.TestCase):
    def test_parse_date(self):
        self.assertEqual(P.parse_date("30/10/2026").day, 30)
        self.assertEqual(P.parse_date("2026-10-30").month, 10)
        with self.assertRaises(AlsaError):
            P.parse_date("30-10")

    def test_action_url(self):
        q = parse_qs(urlparse(P.action_url("Step2Action", "TOK")).query)
        self.assertEqual(q["p_auth"], ["TOK"])
        self.assertEqual(q[f"_{P.PID}_javax.portlet.action"], ["Step2Action"])
        self.assertEqual(q["p_p_lifecycle"], ["1"])

    def test_step_three_resource_url(self):
        # Regression check: an extra "p_" broke this parameter.
        q = parse_qs(urlparse(P.resource_url("UpdateDiscountsResource", paso3=True)).query)
        self.assertEqual(q[P.PRIV + "p_p_lifecycle"], ["1"])
        self.assertEqual(q["p_p_lifecycle"], ["2"])
        self.assertNotIn("p_p_resource_id", parse_qs(urlparse(P.action_url("X", "T")).query))

    def test_journey_search_url(self):
        q = parse_qs(urlparse(P.journey_search_url("T", "337", "630", "30/10/2026")).query)
        self.assertEqual((q["originStationId"], q["destinationStationId"], q["departureDate"]),
                         (["337"], ["630"], ["30/10/2026"]))
        self.assertEqual(q["passengerType-4"], ["1"])

    def test_ticket_search_url(self):
        self.assertIn("searchTicketAction", P.find_ticket_url("T"))
        c = P.ticket_search_fields("LOC", "DOC")
        self.assertEqual((c["locator"], c["nif"], c["searchType"]), ("LOC", "DOC", "1"))

    DATOS = {"nombre": "Ana", "apellidos": "Prueba Test", "documento": "12345678Z",
             "email": "a@example.com", "telefono": "600000000",
             "descuento": {"type": 52, "percentage": 100}}

    def test_payment_payload(self):
        p = P.payment_payload(self.DATOS)
        self.assertEqual(p["contactData"]["email"], "a@example.com")
        self.assertEqual(p["passengerDataArray"][0]["personalInfo"]["document"]["documentNumber"], "12345678Z")
        self.assertEqual(p["paymentData"]["mainPaymentMethodId"], "8")

    def test_discount_payload(self):
        d = P.discount_payload(self.DATOS)
        self.assertEqual(d["passengerDiscountData"], {"type": "52", "accumulative": "N", "percentage": 100})
        self.assertEqual(d["extraPassengerDiscountData"]["documentNumber"], "12345678Z")
        self.assertIsNone(P.discount_payload({**self.DATOS, "descuento": None}))


class Parsers(unittest.TestCase):
    def test_ticket_results(self):
        r = parsers.parse_ticket_results(leer("resultados.html"))
        self.assertEqual(len(r), 2)
        a, b = r
        self.assertEqual((a["localizador"], a["num_billete"], a["trayecto"], a["fecha"], a["hora"], a["pos"]),
                         ("ABC123", "1111-2222", "Cáceres -> Mérida", "30/10/2026", "18:15", "0"))
        self.assertTrue(a["se_puede_anular"])
        self.assertIn("voidTicketActionNavegalia", a["_href_anular"])
        self.assertNotIn("&amp;", a["_href_anular"])
        self.assertTrue(b["anulado"])
        self.assertFalse(b["se_puede_anular"])

    def test_empty_ticket_results(self):
        self.assertEqual(parsers.parse_ticket_results("<html>nada</html>"), [])

    def test_cancellation_page(self):
        i = parsers.parse_cancellation_page(leer("cancellation_page.html"))
        self.assertEqual(i["importe_a_devolver_eur"], 3.25)
        self.assertIn("cancellationTicketAction", i["url_final"])
        self.assertNotIn("&amp;", i["url_final"])
        self.assertEqual(parsers.parse_cancellation_page("<p>x</p>"),
                         {"url_final": None, "importe_a_devolver_eur": None})

    def test_upcoming_tickets(self):
        r = parsers.parse_upcoming_tickets(leer("upcoming_tickets.html"))
        self.assertEqual(r, [{"localizador": "ABC123", "fecha": "30/10/2026", "origen": "Cáceres",
                              "destino": "Mérida", "_doc": "12345678Z"}])

    def test_ticket_info(self):
        r = parsers.parse_ticket_info(json.loads(leer("ticket_info.json")))
        self.assertEqual(r[0]["tramo"], "ida")
        self.assertEqual((r[0]["salida"], r[0]["asiento"], r[0]["tarifa"]), ("18:15", "12", "Joven"))
        self.assertNotIn("documentNumber", json.dumps(r))

    def test_journeys(self):
        v = parsers.parse_journeys(json.loads(leer("journeys.json")))
        self.assertTrue(v[0]["a_la_venta"])
        self.assertEqual(v[0]["precio_eur"], 5.5)
        self.assertFalse(v[1]["a_la_venta"])
        self.assertEqual(v[1]["aviso"], "No hay plazas disponibles.")
        self.assertIsNone(v[0]["aviso"])

    def test_cancellation_and_purchase_success(self):
        self.assertTrue(parsers.cancellation_succeeded("<p>La anulación ha finalizado con éxito</p>"))
        self.assertFalse(parsers.cancellation_succeeded("<p>error</p>"))
        self.assertEqual(parsers.purchase_succeeded('<h1>Gracias por su compra</h1> "localizador":"XYZ789"'), (True, "XYZ789"))
        self.assertEqual(parsers.purchase_succeeded("<p>nada</p>"), (False, None))


if __name__ == "__main__":
    unittest.main()


