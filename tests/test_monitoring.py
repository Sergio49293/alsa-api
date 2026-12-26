import asyncio
import unittest
from datetime import datetime

from alsa.policy import PurchasePolicy
from notifications import Notifier
from errors import AlsaError
from monitoring import parse_hours, monitor_availability
from monitoring.polling import summarize_probe, probe_rate_limit


def journey(h, venta, aviso=None):
    return {"salida": h, "a_la_venta": venta, "precio_eur": 5.5, "aviso": aviso}


class MonitoredService:
    def __init__(self, busquedas, preparar=None, confirm=None):
        self.busquedas, self.preparar, self.confirm, self.compras = list(busquedas), preparar, confirm, 0

    async def search_journeys(self, *a):
        b = self.busquedas.pop(0)
        if isinstance(b, Exception):
            raise b
        return {"ruta": "A -> B", "viajes": b}

    async def prepare_purchase(self, *a):
        if isinstance(self.preparar, Exception):
            raise self.preparar
        return self.preparar

    async def confirm_purchase(self, pid):
        self.compras += 1
        return self.confirm


def run_async(servicio, comprar=True, hora="18:15", ahora=None, **kw):
    notifications, logs, esperas = [], [], []

    async def dormir(s):
        esperas.append(s)
    encaja, mx = parse_hours(hora)
    ahora = ahora or (lambda: datetime(2026, 10, 30, 10, 0))
    cod = asyncio.run(monitor_availability(servicio, "a", "b", "30/10/2026", encaja, mx, comprar, 300, notifications.append,
                              logs.append, dormir=dormir, ahora=ahora, **kw))
    return cod, notifications, logs, esperas


OK = {"id_compra": "p", "se_puede_comprar": True, "ruta": "A -> B", "salida": "18:15"}


class MonitoringTests(unittest.TestCase):
    def test_parse_hours(self):
        e, mx = parse_hours("13:30,18:15")
        self.assertTrue(e("18:15") and not e("14:00"))
        self.assertEqual(mx, "18:15")
        e, mx = parse_hours("12:00-15:00")
        self.assertTrue(e("13:30") and not e("16:00"))
        with self.assertRaises(AlsaError):
            parse_hours("25:99")

    def test_wait_and_purchase(self):
        s = MonitoredService([[journey("18:15", False, "No hay plazas")], [journey("18:15", True)]], OK,
                             {"comprado": True, "localizador": "L1"})
        cod, notifications, _, esperas = run_async(s)
        self.assertEqual((cod, s.compras, len(esperas)), (0, 1, 1))
        self.assertTrue(270 <= esperas[0] <= 330)  # 300 s con jitter +-10 %
        self.assertIn("COMPRADO", notifications[0])

    def test_notify_only_does_not_purchase(self):
        s = MonitoredService([[journey("18:15", True)]])
        cod, notifications, _, _ = run_async(s, comprar=False)
        self.assertEqual((cod, s.compras), (2, 0))
        self.assertIn("no compro", notifications[0])

    def test_policy_can_block_purchase(self):
        s = MonitoredService([[journey("18:15", True)]], {**OK, "se_puede_comprar": False,
                                                       "aviso": "El total no es 0,00 EUR"})
        cod, notifications, _, _ = run_async(s)
        self.assertEqual((cod, s.compras), (2, 0))
        self.assertIn("NO compro", notifications[0])

    def test_unconfirmed_purchase_is_not_retried(self):
        s = MonitoredService([[journey("18:15", True)]], OK, {"comprado": False})
        cod, notifications, _, _ = run_async(s)
        self.assertEqual((cod, s.compras), (3, 1))
        self.assertIn("REVISA", notifications[0])

    def test_schedule_ignores_other_departures(self):
        s = MonitoredService([[journey("13:30", True)], [journey("18:15", True)]], OK, {"comprado": True})
        cod, _, _, esperas = run_async(s, hora="18:15")
        self.assertEqual((cod, len(esperas)), (0, 1))

    def test_consecutive_errors_stop_monitoring(self):
        s = MonitoredService([AlsaError("red")] * 5)
        cod, notifications, _, esperas = run_async(s, politica=PurchasePolicy(max_errores_monitoring=5))
        self.assertEqual(cod, 4)
        self.assertEqual(len(esperas), 4)
        self.assertGreater(esperas[3], esperas[0])  # Backoff increases after each failure.

    def test_success_resets_error_counter(self):
        s = MonitoredService([AlsaError("x")] * 4 + [[journey("18:15", False)]] + [AlsaError("x")] * 4
                             + [[journey("18:15", True)]], OK, {"comprado": True})
        self.assertEqual(run_async(s)[0], 0)

    def test_fatal_error_stops_immediately(self):
        s = MonitoredService([AlsaError("datos.json: falta rellenar 'email'")] * 5)
        self.assertEqual(run_async(s)[0], 4)

    def test_lost_seat_continues_monitoring(self):
        s = MonitoredService([[journey("18:15", True)], [journey("18:15", True)]], None, {"comprado": True})
        s.preparar = AlsaError("Ese journey no esta a la venta.")
        n = {"i": 0}

        async def prepare(*a):
            n["i"] += 1
            if n["i"] == 1:
                raise AlsaError("Ese journey no esta a la venta.")
            return OK
        s.prepare_purchase = prepare
        cod, _, logs, _ = run_async(s)
        self.assertEqual(cod, 0)
        self.assertTrue(any("desaparecio" in l for l in logs))

    def test_past_journey_stops_monitoring(self):
        s = MonitoredService([])
        cod, notifications, _, _ = run_async(s, ahora=lambda: datetime(2026, 10, 31, 0, 0))
        self.assertEqual(cod, 5)


class PollingTests(unittest.TestCase):
    def run_sondeo(self, resultados, niveles=(300, 60), checks=2):
        it = iter(resultados)

        async def chequeo():
            return next(it)

        async def dormir(s):
            pass
        return asyncio.run(probe_rate_limit(chequeo, list(niveles), checks, dormir=dormir, log=lambda *_: None))

    ok = {"ok": True, "segundos": 1}
    mal = {"ok": False, "explicito": False, "motivo": "x", "segundos": 1}
    bloqueo = {"ok": False, "explicito": True, "motivo": "429", "segundos": 1}

    def test_probe_without_rate_limit(self):
        r = self.run_sondeo([self.ok] * 4)
        self.assertEqual((r["limite"], r["ultimo_bueno"], r["comprobaciones"]), (False, 60, 4))
        self.assertIn("No se detecto", summarize_probe(r))

    def test_explicit_limit_signal_stops_immediately(self):
        r = self.run_sondeo([self.ok, self.ok, self.bloqueo])
        self.assertEqual((r["limite"], r["ultimo_bueno"], r["fallo_en"]), (True, 300, 60))
        self.assertIn("600", summarize_probe(r))  # Recommends twice the last successful interval, with a 120-second minimum.

    def test_two_consecutive_probe_failures(self):
        self.assertTrue(self.run_sondeo([self.ok, self.mal, self.mal])["limite"])
        self.assertFalse(self.run_sondeo([self.ok, self.mal, self.ok, self.ok])["limite"])


class NotificationTests(unittest.TestCase):
    def test_telegram_is_optional_and_failure_tolerant(self):
        logs, enviados = [], []
        Notifier(logs.append)("hola")                        # Without Telegram, only log the notification.
        self.assertEqual(len(logs), 1)
        Notifier(logs.append, "tok", "chat", send=enviados.append)("hola")
        self.assertEqual(enviados, ["Alsa: hola"])

        def fail(_):
            raise OSError("sin red")
        logs.clear()
        Notifier(logs.append, "tok", "chat", send=fail)("hola")   # A Telegram failure does not interrupt the app.
        self.assertTrue(any("Telegram" in l for l in logs))


if __name__ == "__main__":
    unittest.main()



