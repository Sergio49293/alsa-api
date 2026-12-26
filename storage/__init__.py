"""Persist passenger data, purchase history, tickets, and session cookies under data/.

All stored files are sensitive. Writes use a temporary file followed by an atomic replace.
This layer does not depend on the Alsa service or agent."""
import json
import os
import tempfile
import time
import unicodedata
from pathlib import Path

from errors import AlsaError

CAMPOS_OBLIGATORIOS = ("nombre", "apellidos", "documento", "email", "telefono")


def _normalize_text(texto):
    t = unicodedata.normalize("NFD", str(texto).strip().lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def journey_key(origen, destino, fecha, hora):
    """Return the normalized identity key used to prevent duplicate journey purchases."""
    return f"{_normalize_text(origen)}|{_normalize_text(destino)}|{fecha}|{hora}"


def load_data(ruta):
    """Load and validate passenger data, including an optional discount."""
    if not os.path.exists(ruta):
        raise AlsaError(f"Falta {ruta}. Copia personal-data.example.json a datos.json y rellenalo.")
    with open(ruta, encoding="utf-8") as f:
        d = json.load(f)
    for k in CAMPOS_OBLIGATORIOS:
        if not d.get(k) or "RELLENA" in str(d[k]):
            raise AlsaError(f"datos.json: falta rellenar '{k}'")
    return d


def _write_json(ruta, datos, **kw):
    ruta = str(ruta)
    carpeta = os.path.dirname(ruta) or "."
    os.makedirs(carpeta, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=carpeta, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(datos, f, **kw)
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


class Storage:
    def __init__(self, dir_datos, ruta_datos_personales=None):
        self.dir = Path(dir_datos)
        self.ruta_datos = Path(ruta_datos_personales) if ruta_datos_personales else self.dir / "personal-data.json"

    @property
    def _purchase_history_path(self):
        return self.dir / "compras.json"

    @property
    def _tickets_file_path(self):
        return self.dir / "billetes.json"

    @property
    def _session_path(self):
        return self.dir / "sesion.json"

    # ---- passenger data ----
    def personal_data(self):
        return load_data(self.ruta_datos)

    journey_key = staticmethod(journey_key)

    # ---- purchase history (duplicate prevention) ----
    def read_purchase_history(self):
        return _read_json(self._purchase_history_path)

    def record_purchase(self, clave):
        reg = self.read_purchase_history()
        reg.append(clave)
        _write_json(self._purchase_history_path, reg)

    # ---- tickets purchased by this app ----
    def read_tickets(self):
        return _read_json(self._tickets_file_path)

    def save_ticket(self, b):
        bs = self.read_tickets()
        bs.append(b)
        _write_json(self._tickets_file_path, bs, ensure_ascii=False, indent=1)

    def mark_canceled(self, localizador):
        """Mark a ticket canceled and release its journey key for a future purchase."""
        bs = self.read_tickets()
        reg = self.read_purchase_history()
        for b in bs:
            if b.get("localizador") == localizador:
                b["anulado"] = True
                try:
                    o, d = [x.strip() for x in b["ruta"].split("->")]
                    k = journey_key(o, d, b["fecha"], b["salida"])
                    reg = [r for r in reg if r != k]
                except Exception:
                    pass
        _write_json(self._tickets_file_path, bs, ensure_ascii=False, indent=1)
        _write_json(self._purchase_history_path, reg)

    # ---- session cookies ----
    def load_cookies(self):
        """Return saved cookies that have not expired."""
        cs = _read_json(self._session_path)
        ahora = time.time()
        return [c for c in cs if c.get("expires") in (None, -1) or c["expires"] > ahora]

    def save_cookies(self, cookies):
        cs = [c for c in cookies if "alsa.es" in c.get("domain", "")]
        _write_json(self._session_path, cs)
        return cs



