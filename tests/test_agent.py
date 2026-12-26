import asyncio
import unittest

from agent.tools import IRREVERSIBLE, Tool, ToolRegistry, build_tool_registry
from agent.core import Agent, system_prompt
from agent.providers import ModelResponse
from tests.fakes import ScriptedConfirmer, ScriptedProvider, FakeService, tool_call

COMPRA = {"tipo": "compra", "resumen": {"ruta": "Cáceres -> Mérida", "fecha": "30/10/2026", "salida": "18:15",
                                        "llegada": "19:20", "total_a_pagar_eur": 0.0}}
ANUL = {"tipo": "anulacion", "resumen": {"localizador": "ABC123", "trayecto": "A -> B", "fecha": "f", "hora": "h",
                                         "importe_a_devolver_eur": 3.0}}
ESTACIONES = ["Moraleja", "Cáceres", "Mérida"]


def run_async(c):
    return asyncio.run(c)


class ToolTests(unittest.TestCase):
    def reg(self, servicio):
        return build_tool_registry(servicio, ESTACIONES)

    def execute(self, servicio, nombre, args, respuesta):
        conf = ScriptedConfirmer(respuesta)
        return run_async(self.reg(servicio).execute(nombre, args, servicio, conf)), conf

    def test_irreversible_requires_confirmation(self):
        with self.assertRaises(ValueError):
            ToolRegistry([Tool("x", "", {}, IRREVERSIBLE, lambda a: None)])
        r = self.reg(FakeService())
        for n in ("confirm_purchase", "confirm_cancellation"):
            self.assertEqual(r.risk_level(n), IRREVERSIBLE)

    def test_purchase_confirmed(self):
        s = FakeService({"p1": COMPRA})
        res, conf = self.execute(s, "confirm_purchase", {"id_compra": "p1"}, "COMPRAR")
        self.assertEqual(res, {"comprado": True})
        self.assertEqual(s.llamado, [("confirm_purchase", "p1")])
        self.assertIn("total 0.0 EUR", conf.vistos[0][1][-1])

    def test_rejected_purchase_is_not_executed(self):
        for resp in ("", "comprar", "si", "COMPRAR YA", "ANULAR"):
            s = FakeService({"p1": COMPRA})
            res, _ = self.execute(s, "confirm_purchase", {"id_compra": "p1"}, resp)
            self.assertFalse(res["comprado"])
            self.assertEqual(s.llamado, [], resp)

    def test_cancellation_confirmed_and_rejected(self):
        s = FakeService({"a1": ANUL})
        res, _ = self.execute(s, "confirm_cancellation", {"id_anulacion": "a1"}, "COMPRAR")
        self.assertFalse(res["anulado"])
        self.assertEqual(s.llamado, [])
        res, _ = self.execute(s, "confirm_cancellation", {"id_anulacion": "a1"}, "ANULAR")
        self.assertTrue(res["anulado"])

    def test_missing_or_wrong_type_proposal(self):
        s = FakeService({"a1": ANUL})
        res, conf = self.execute(s, "confirm_purchase", {"id_compra": "a1"}, "COMPRAR")  # This proposal is a cancellation.
        self.assertIn("error", res)
        self.assertEqual((s.llamado, conf.vistos), ([], []))
        res, _ = self.execute(s, "confirm_purchase", {}, "COMPRAR")
        self.assertIn("error", res)

    def test_warning_without_session(self):
        s = FakeService({"p1": COMPRA}, sesion=False)
        _, conf = self.execute(s, "confirm_purchase", {"id_compra": "p1"}, "")
        self.assertIn("invitado", conf.vistos[0][1][0])

    def test_errors_return_as_data(self):
        s = FakeService()
        res, _ = self.execute(s, "no_existe", {}, "")
        self.assertIn("error", res)
        res, _ = self.execute(s, "search_journeys", {}, "")   # A required argument is missing.
        self.assertIn("error", res)

    def test_schemas(self):
        e = self.reg(FakeService()).schemas()
        self.assertEqual([x["function"]["name"] for x in e],
                         ["search_journeys", "search_weekend", "prepare_purchase", "confirm_purchase",
                          "list_tickets", "get_ticket", "prepare_cancellation", "confirm_cancellation"])
        self.assertEqual(e[0]["function"]["parameters"]["properties"]["origen"]["type"], "string")


class AgentCoreTests(unittest.TestCase):
    def agent(self, respuestas, servicio=None, **kw):
        s = servicio or FakeService()
        p = ScriptedProvider(respuestas)
        return Agent(p, build_tool_registry(s, ESTACIONES), s, ScriptedConfirmer(""), salida=lambda *_: None, **kw), p, s

    def test_tool_and_response(self):
        a, p, s = self.agent([tool_call("search_journeys", '{"origen":"Cáceres","destino":"Mérida","fecha":"30/10/2026"}'),
                               ModelResponse(texto="Hay 0 viajes")])
        msgs = [{"role": "user", "content": "hola"}]
        self.assertEqual(run_async(a.run_turn(msgs)), "Hay 0 viajes")
        self.assertEqual(s.llamado[0][0], "search_journeys")
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "tool", "assistant"])
        self.assertEqual(msgs[2]["tool_call_id"], "c1")

    def test_invalid_json_arguments_do_not_crash(self):
        a, _, _ = self.agent([tool_call("search_journeys", "{no json"), ModelResponse(texto="ok")])
        self.assertEqual(run_async(a.run_turn([{"role": "user", "content": "x"}])), "ok")

    def test_step_limit(self):
        a, _, _ = self.agent([tool_call("list_tickets")] * 3, max_pasos=3)
        self.assertIn("Demasiados pasos", run_async(a.run_turn([{"role": "user", "content": "x"}])))

    def test_model_cannot_skip_confirmation(self):
        s = FakeService({"p1": COMPRA})
        a, _, _ = self.agent([tool_call("confirm_purchase", '{"id_compra":"p1"}'), ModelResponse(texto="fin")], s)
        run_async(a.run_turn([{"role": "user", "content": "compra"}]))
        self.assertEqual(s.llamado, [])  # The fake confirmer declines, so nothing runs.

    def test_system_prompt(self):
        p = system_prompt(ESTACIONES)
        self.assertIn("Moraleja, Cáceres, Mérida", p)
        self.assertIn("Nunca inventes", p)


if __name__ == "__main__":
    unittest.main()



