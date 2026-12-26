"""Sanitized JSONL logging for requests and responses sent to alsa.es.

Traffic logging is disabled by default. Structured bodies can be included with additional
redaction; HTML and free text are omitted to avoid leaking unstructured personal data."""
import asyncio
import json
import re
import time
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

OCULTO = "***"
CLAVES_SENSIBLES = {
    "cookie", "set-cookie", "authorization", "p_auth", "checksum", "tabuuid", "x-tab-uuid",
    "documentnumber", "documento", "nif", "niforpassport2", "personalid", "locator", "localizador",
    "name", "fullname", "surname", "nombre", "apellidos", "email", "phonenumber", "telefono",
    "ccard", "digits", "googlepaytoken", "token", "qr", "qrtext", "qrcode", "barcode",
    "ticketnumber", "ticketid", "bookingreference",
}
_CLAVES_SENSIBLES_NORMALIZADAS = {
    re.sub(r"[^a-z0-9]", "", clave.lower()) for clave in CLAVES_SENSIBLES
}
TIPOS_POR_DEFECTO = ("document", "xhr", "fetch")
_DOC = re.compile(r"\b[XYZxyz]?\d{7,8}[A-Za-z]\b")  # Spanish national ID / foreign resident ID.
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_TELEFONO = re.compile(r"(?<!\d)(?:\+34[\s.-]?)?[6789](?:[\s.-]?\d){8}(?!\d)")
CUERPO_NO_ESTRUCTURADO = "[cuerpo omitido: formato no estructurado]"


def _is_sensitive(clave):
    k = re.sub(r"[^a-z0-9]", "", str(clave).lower())
    return any(k == s or k.endswith(s) for s in _CLAVES_SENSIBLES_NORMALIZADAS)


def _redact_free_text(texto):
    return _TELEFONO.sub(OCULTO, _EMAIL.sub(OCULTO, _DOC.sub(OCULTO, texto)))


def redact_url(url):
    partes = urlsplit(url)
    q = [(k, OCULTO if _is_sensitive(k) else v) for k, v in parse_qsl(partes.query, keep_blank_values=True)]
    return urlunsplit((partes.scheme, partes.netloc, partes.path, urlencode(q, quote_via=quote, safe="*"), ""))


def redact_headers(cab):
    return {
        k: OCULTO if _is_sensitive(k) else redact_url(v) if k.lower() == "referer" else v
        for k, v in (cab or {}).items()
    }


def redact_json(obj):
    if isinstance(obj, dict):
        return {k: (OCULTO if _is_sensitive(k) and v not in (None, "", False) else redact_json(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_json(x) for x in obj]
    if isinstance(obj, str):
        s = obj.strip()
        if s[:1] in "{[":  # JSON embedded in a string, such as processPaymentData.
            try:
                return json.dumps(redact_json(json.loads(s)), ensure_ascii=False)
            except ValueError:
                pass
        return _redact_free_text(obj)
    return obj


def redact_text(texto, max_chars=2000):
    """Redact structured JSON and form data; omit HTML and free text."""
    if not texto:
        return texto
    try:
        obj = json.loads(texto)
        if not isinstance(obj, (dict, list)):
            return CUERPO_NO_ESTRUCTURADO
        out = json.dumps(redact_json(obj), ensure_ascii=False)
    except ValueError:
        if "=" in texto and "<" not in texto[:50]:
            campos = [(k, OCULTO if _is_sensitive(k.split("_")[-1]) or _is_sensitive(k) else
                       redact_json(v)) for k, v in parse_qsl(texto, keep_blank_values=True)]
            out = urlencode(campos, quote_via=quote, safe="*{}\":,[]")
        else:
            return CUERPO_NO_ESTRUCTURADO
    return out if len(out) <= max_chars else out[:max_chars] + f"...[+{len(out) - max_chars} caracteres]"


class TrafficRecorder:
    def __init__(self, ruta, cuerpos=False, tipos=TIPOS_POR_DEFECTO, reloj=time.time):
        self.ruta, self.cuerpos, self.tipos, self._reloj = ruta, cuerpos, tuple(tipos), reloj
        self._tareas = set()

    def record(self, evento):
        evento = {"t": round(self._reloj(), 3), **evento}
        try:
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            with open(self.ruta, "a", encoding="utf-8") as f:
                f.write(json.dumps(evento, ensure_ascii=False) + "\n")
        except OSError:
            pass  # Logging must never interrupt a purchase.

    def _is_interesting(self, req):
        return req.resource_type in self.tipos

    def _on_request(self, req):
        if not self._is_interesting(req):
            return
        ev = {"ev": "peticion", "metodo": req.method, "tipo": req.resource_type, "url": redact_url(req.url)}
        if self.cuerpos:
            ev["cabeceras"] = redact_headers(req.headers)
            if req.post_data:
                ev["cuerpo"] = redact_text(req.post_data)
        self.record(ev)

    def _on_response(self, resp):
        req = resp.request
        if not self._is_interesting(req):
            return
        self.record({"ev": "respuesta", "estado": resp.status, "metodo": req.method,
                        "url": redact_url(resp.url), "mime": (resp.headers or {}).get("content-type")})
        if self.cuerpos:
            t = asyncio.ensure_future(self._read_body(resp))
            self._tareas.add(t)
            t.add_done_callback(self._tareas.discard)

    async def _read_body(self, resp):
        try:
            txt = await resp.text()
        except Exception:
            return  # Redirects and similar responses have no body.
        self.record({"ev": "cuerpo_respuesta", "url": redact_url(resp.url), "cuerpo": redact_text(txt)})

    async def close(self, timeout=2):
        """Wait for response-body reads and cancel tasks that exceed the timeout."""
        tareas = list(self._tareas)
        if not tareas:
            return
        terminadas, pendientes = await asyncio.wait(tareas, timeout=timeout)
        for tarea in pendientes:
            tarea.cancel()
        if pendientes:
            await asyncio.gather(*pendientes, return_exceptions=True)
        self._tareas.difference_update(terminadas | pendientes)

    def _on_failure(self, req):
        if self._is_interesting(req):
            self.record({"ev": "fallo", "metodo": req.method, "url": redact_url(req.url),
                            "motivo": getattr(req, "failure", None)})

    def attach(self, contexto):
        """Attach the traffic recorder to a Playwright context."""
        contexto.on("request", self._on_request)
        contexto.on("response", self._on_response)
        contexto.on("requestfailed", self._on_failure)


def from_config(cfg):
    """Create a traffic recorder from configuration, or return None when disabled."""
    if not cfg.traffic:
        return None
    return TrafficRecorder(cfg.traffic, cuerpos=cfg.traffic_bodies)



