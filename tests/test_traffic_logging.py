import asyncio
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from audit_log.traffic import (
    CUERPO_NO_ESTRUCTURADO,
    TrafficRecorder,
    redact_headers,
    redact_text,
    redact_url,
)

DNI = "12345678Z"


class RedactionTests(unittest.TestCase):
    def test_url_redaction(self):
        u = redact_url(f"https://www.alsa.es/x?p_auth=SECRETO&originStationId=337&_A_checksum=CS&documentNumber={DNI}")
        self.assertNotIn("SECRETO", u)
        self.assertNotIn("CS&", u + "&")
        self.assertNotIn(DNI, u)
        self.assertIn("originStationId=337", u)  # Non-sensitive values are preserved.

    def test_header_redaction(self):
        c = redact_headers({
            "Cookie": "a=b",
            "Accept": "x",
            "X-Tab-UUID": "u",
            "Referer": "https://alsa.es/?p_auth=SECRETO",
        })
        self.assertEqual(c, {
            "Cookie": "***",
            "Accept": "x",
            "X-Tab-UUID": "***",
            "Referer": "https://alsa.es/?p_auth=***",
        })

    def test_nested_json_form_redaction(self):
        cuerpo = json.dumps({"contactData": {"email": "a@b.c", "personalInfo": {"name": "Ana", "surname": "Prueba",
                             "document": {"documentNumber": DNI}}, "phone": {"phoneNumber": "600000000"}}})
        from urllib.parse import quote
        out = redact_text("processPaymentData=" + quote(cuerpo))
        for secreto in ("a@b.c", "Ana", "Prueba", DNI, "600000000"):
            self.assertNotIn(secreto, out)

    def test_json_and_free_text_redaction(self):
        out = redact_text(json.dumps({"documentNumber": DNI, "nota": f"dni {DNI}", "n": 5}))
        self.assertNotIn(DNI, out)
        self.assertIn('"n": 5', out)
        html = redact_text(f"<p>Hola Ada Prueba {DNI}</p>")
        self.assertEqual(html, CUERPO_NO_ESTRUCTURADO)
        self.assertNotIn("Ada Prueba", html)

    def test_ticket_response_personal_data_redaction(self):
        body = json.dumps({
            "paxFullName": "Ada Ejemplo",
            "paxDocumentNumber": DNI,
            "outwardLegsData": [{"qrText": "QR-PRIVADO"}],
        })
        out = redact_text(body)
        for secreto in ("Ada Ejemplo", DNI, "QR-PRIVADO"):
            self.assertNotIn(secreto, out)
        self.assertIn('"paxFullName": "***"', out)

    def test_text_truncation(self):
        texto = json.dumps({"nota": "x" * 5000})
        self.assertIn("caracteres]", redact_text(texto, max_chars=100))

    def test_close_cancels_pending_body_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = TrafficRecorder(Path(tmp) / "trafico.jsonl", cuerpos=True)

            async def caso():
                tarea = asyncio.create_task(asyncio.sleep(60))
                reg._tareas.add(tarea)
                await reg.close(timeout=0)
                self.assertTrue(tarea.cancelled())
                self.assertFalse(reg._tareas)

            asyncio.run(caso())


class _H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(b'{"ok": true, "email": "a@b.c"}')

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); self.rfile.read(n)
        self.do_GET()

    def log_message(self, *a):
        pass


class BrowserTests(unittest.TestCase):
    """Playwright real contra un servidor local (nada sale a Internet)."""

    def run_async(self, cuerpos):
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            self.skipTest("playwright no instalado")
        srv = HTTPServer(("127.0.0.1", 0), _H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_port}"
        tmp = tempfile.TemporaryDirectory()
        ruta = Path(tmp.name) / "t.jsonl"
        reg = TrafficRecorder(ruta, cuerpos=cuerpos)

        async def main():
            async with async_playwright() as pw:
                b = await pw.chromium.launch()
                ctx = await b.new_context()
                reg.attach(ctx)
                page = await ctx.new_page()
                await page.goto(base + "/")
                await page.evaluate("""async (b) => {
                    await fetch(b + "/api?p_auth=SECRETO&documentNumber=12345678Z");
                    await fetch(b + "/post", {method: "POST", body: "nif=12345678Z&a=1",
                        headers: {"Content-Type": "application/x-www-form-urlencoded"}});
                }""", base)
                await page.wait_for_timeout(500)
                await b.close()
        try:
            asyncio.run(main())
        except Exception as e:
            self.skipTest(f"no se pudo lanzar Chromium: {type(e).__name__}")
        finally:
            srv.shutdown()
            srv.server_close()
        lineas = [json.loads(x) for x in ruta.read_text(encoding="utf-8").splitlines()]
        tmp.cleanup()
        return lineas

    def test_without_bodies(self):
        ev = self.run_async(False)
        txt = json.dumps(ev)
        self.assertTrue(any(e["ev"] == "peticion" and "/api" in e["url"] for e in ev))
        self.assertTrue(any(e["ev"] == "respuesta" and e["estado"] == 200 for e in ev))
        for secreto in ("SECRETO", "12345678Z", "a@b.c"):
            self.assertNotIn(secreto, txt)
        self.assertFalse(any("cuerpo" in e or "cabeceras" in e for e in ev))

    def test_with_redacted_bodies(self):
        ev = self.run_async(True)
        txt = json.dumps(ev)
        for secreto in ("SECRETO", "12345678Z", "a@b.c"):
            self.assertNotIn(secreto, txt)
        self.assertTrue(any(e["ev"] == "cuerpo_respuesta" for e in ev))
        self.assertTrue(any(e.get("cuerpo") and "nif=***" in e["cuerpo"] for e in ev if e["ev"] == "peticion"))


if __name__ == "__main__":
    unittest.main()


