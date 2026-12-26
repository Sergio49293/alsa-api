"""AlsaService, the Python API for Alsa. It has no model or command-line dependencies.

Chat, availability monitoring, and other callers share this service. Purchases and cancellations
use two phases: prepare an operation, then confirm it after explicit local user approval. Pending
proposals are kept in memory and expire according to the purchase policy."""
import json
import re
import time
import uuid
from datetime import date, datetime, timedelta

from alsa import parsers, protocol as P
from alsa.browser import fetch_json, get_auth_token
from alsa.policy import PurchasePolicy
from alsa.protocol.stations import StationCatalog
from errors import AlsaError

TIMEOUT_MS = 45000


class AlsaService:
    def __init__(self, navegador, storage, catalogo=None, politica=None):
        """Accept injected dependencies; this service does not read configuration or the environment."""
        self.navegador = navegador
        self.storage = storage
        self.catalogo = catalogo or StationCatalog()
        self.politica = politica or PurchasePolicy()
        self._pendientes = {}  # ID -> {"type", "page", "summary", "created", ...}.

    # ------------------------------------------------------------ utilities
    def _personal_data(self):
        return self.storage.personal_data()

    async def session_status(self):
        return await self.navegador.session_status()

    async def close(self):
        try:
            for p in list(self._pendientes.values()):
                await self.navegador.close_page(p["page"])
        finally:
            self._pendientes.clear()
            await self.navegador.close()

    async def _cleanup_expired(self):
        ahora = time.time()
        for k in [k for k, p in self._pendientes.items()
                  if ahora - p["creado"] > self.politica.caducidad_propuesta_s]:
            await self.navegador.close_page(self._pendientes.pop(k)["page"])

    def pending_summary(self, pid, tipo=None):
        """Return a pending proposal summary, or None if missing, expired, or of another type."""
        p = self._pendientes.get(pid)
        if not p or (tipo and p["tipo"] != tipo):
            return None
        return p["resumen"]

    async def _station_list(self, page, recurso, origen_id=None):
        extra = {"usualStations": "false"}
        if origen_id is not None:
            extra["originStationId"] = str(origen_id)
        respuesta = await fetch_json(page, None, P.resource_url(recurso, extra))
        if respuesta["status"] != 200 or not isinstance(respuesta["json"], list):
            raise AlsaError(f"Alsa no devolvió la lista de estaciones ({respuesta['status']}).")
        return respuesta["json"]

    async def _resolve_route(self, page, origen, destino):
        try:
            origen_id, origen_nombre = self.catalogo.resolve(origen)
        except AlsaError:
            origenes = await self._station_list(page, "GetOriginsResourceCommand")
            resuelto = StationCatalog.find_in_list(origen, origenes)
            if not resuelto:
                raise AlsaError(f"Alsa no encontró la estación de origen '{origen}'.")
            origen_id, origen_nombre = resuelto
            self.catalogo.remember(origen, origen_id, origen_nombre)

        try:
            destino_id, destino_nombre = self.catalogo.resolve(destino)
        except AlsaError:
            destinos = await self._station_list(
                page, "GetDestinationsResourceCommand", origen_id=origen_id)
            resuelto = StationCatalog.find_in_list(destino, destinos)
            if not resuelto:
                raise AlsaError(
                    f"Alsa no encontró '{destino}' como destino desde '{origen_nombre}'.")
            destino_id, destino_nombre = resuelto
            self.catalogo.remember(destino, destino_id, destino_nombre)
        return origen_id, origen_nombre, destino_id, destino_nombre

    async def resolve_stations(self, origen, destino):
        """Resolve and cache station names using Alsa's own station resources."""
        page = await self.navegador.new_page()
        try:
            await page.goto(P.BASE + "/", wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            return await self._resolve_route(page, origen, destino)
        finally:
            await self.navegador.close_page(page)

    async def _open_journey_search(self, origen, destino, fecha):
        """Open a page, search, and return the page, auth token, journey JSON, and tab UUID."""
        page = await self.navegador.new_page()
        try:
            await page.goto(P.BASE + "/", wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            o_id, _, d_id, _ = await self._resolve_route(page, origen, destino)
            token = await get_auth_token(page)
            if not token:
                raise AlsaError("No se pudo obtener p_auth (posible bloqueo anti-bot).")
            async with page.expect_response(
                    lambda r: "GetJourneyListResource" in r.url and "journeyDirection=I" in r.url,
                    timeout=TIMEOUT_MS) as info:
                await page.goto(P.journey_search_url(token, o_id, d_id, fecha),
                                wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            resp = await info.value
            lista = await resp.json()
            cab = await resp.request.all_headers()
            # Alsa scopes the cart to X-Tab-UUID, so reuse the value from its own request.
            return page, token, lista, cab.get("x-tab-uuid") or str(uuid.uuid4())
        except Exception:
            await self.navegador.close_page(page)
            raise

    # ------------------------------------------------------------ queries
    async def search_journeys(self, origen, destino, fecha):
        f = P.parse_date(fecha).strftime(P.FORMATO_FECHA)
        page, _, lista, _ = await self._open_journey_search(origen, destino, f)
        await self.navegador.close_page(page)
        return {"ruta": f"{self.catalogo.resolve(origen)[1]} -> {self.catalogo.resolve(destino)[1]}",
                "fecha": f, "viajes": parsers.parse_journeys(lista)}

    async def search_weekend(self, origen, destino, viernes, hoy=None):
        """Search Friday, Saturday, and Sunday from the supplied Friday date."""
        hoy = hoy or date.today()
        v = P.parse_date(viernes).date()
        out = {}
        for i, dia in enumerate(("viernes", "sabado", "domingo")):
            f = v + timedelta(days=i)
            if f < hoy:
                out[dia] = {"fecha": f.strftime(P.FORMATO_FECHA), "nota": "fecha pasada"}
            else:
                out[dia] = await self.search_journeys(origen, destino, f.strftime(P.FORMATO_FECHA))
        return out

    # ------------------------------------------------------------ account tickets
    async def list_my_tickets(self):
        """List upcoming tickets from the signed-in account, regardless of where they were purchased."""
        page = await self.navegador.new_page()
        try:
            await page.goto(P.BASE + "/", wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            try:
                await page.wait_for_selector(".busplus-next-journeys__journey", timeout=10000, state="attached")
            except Exception:
                raise AlsaError("No veo 'Mis proximos viajes': probablemente la sesion no esta iniciada. "
                                "Ejecuta: python -m cli login")
            items = parsers.parse_upcoming_tickets(await page.content())
            if not items:
                raise AlsaError("La pagina principal no lista billetes (sin viajes proximos, o ha cambiado el formato).")
            por_loc = {}
            for it in items:
                por_loc.setdefault(it["localizador"], {"doc": it["_doc"], "proximos": []})["proximos"].append(
                    {"fecha": it["fecha"], "ruta": f"{it['origen']} -> {it['destino']}"})
            billetes = []
            for loc, v in por_loc.items():
                det = None
                try:
                    r = await page.evaluate(
                        """async ([url, loc, doc]) => {
                            const r = await fetch(url, {method: "POST", credentials: "same-origin",
                                headers: {"Content-Type": "application/json"},
                                body: JSON.stringify({localizador: loc, documentNumber: doc})});
                            return {status: r.status, texto: await r.text()};
                        }""", [P.ticket_info_url(), loc, v["doc"]])
                    if r["status"] == 200:
                        det = parsers.parse_ticket_info(json.loads(r["texto"]))
                except Exception:
                    det = None
                billetes.append({"localizador": loc, "proximos_tramos": v["proximos"], "detalle": det})
            return {"total_localizadores": len(billetes), "billetes": billetes}
        finally:
            await self.navegador.close_page(page)

    async def _find_ticket(self, localizador, documento):
        """Find a ticket by booking reference and document number using Alsa's form flow.
        """
        page = await self.navegador.new_page()
        try:
            await page.goto(P.GESTION, wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            token = await get_auth_token(page)
            if not token:
                raise AlsaError("No se pudo obtener p_auth en la pagina de gestion.")
            pre = f"_{P.APID}_"
            async with page.expect_navigation(wait_until="domcontentloaded", timeout=TIMEOUT_MS):
                await page.evaluate(
                    """([url, campos, pre]) => {
                        const f = document.createElement("form"); f.method = "post"; f.action = url;
                        for (const [k, v] of Object.entries(campos)) {
                            const i = document.createElement("input"); i.type = "hidden";
                            i.name = pre + k; i.value = v; f.appendChild(i);
                        }
                        document.body.appendChild(f); f.submit();
                    }""", [P.find_ticket_url(token), P.ticket_search_fields(localizador, documento), pre])
            html = await page.content()
            return page, parsers.parse_ticket_results(html), html
        except Exception:
            await self.navegador.close_page(page)
            raise

    async def get_ticket(self, localizador):
        d = self._personal_data()
        page, billetes, _ = await self._find_ticket(localizador, d["documento"])
        await self.navegador.close_page(page)
        if not billetes:
            raise AlsaError("No se encontro ningun billete con ese localizador y tu documento.")
        return {"localizador": localizador,
                "billetes": [{k: v for k, v in b.items() if not k.startswith("_")} for b in billetes]}

    # ------------------------------------------------------------ cancellation (two phases)
    async def prepare_cancellation(self, localizador, pos="0"):
        await self._cleanup_expired()
        d = self._personal_data()
        page, billetes, _ = await self._find_ticket(localizador, d["documento"])
        try:
            b = next((x for x in billetes if str(x["pos"]) == str(pos)), None)
            if not b or not b["_href_anular"]:
                raise AlsaError("Ese billete no existe o no se puede anular (quiza ya esta anulado).")
            await page.goto(b["_href_anular"], wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            await page.wait_for_timeout(1500)  # Angular renders the amount here.
            info = parsers.parse_cancellation_page(await page.content())
            if not info["url_final"]:
                raise AlsaError("No encontre el boton de confirm anulacion.")
        except Exception:
            await self.navegador.close_page(page)
            raise
        pid = uuid.uuid4().hex[:8]
        res = {"id_anulacion": pid, "localizador": localizador, "num_billete": b["num_billete"],
               "trayecto": b["trayecto"], "fecha": b["fecha"], "hora": b["hora"],
               "importe_a_devolver_eur": info["importe_a_devolver_eur"]}
        self._pendientes[pid] = {"tipo": "anulacion", "page": page, "url_final": info["url_final"],
                                 "resumen": res, "creado": time.time()}
        return res

    async def confirm_cancellation(self, pid):
        await self._cleanup_expired()
        p = self._pendientes.get(pid)
        if not p or p["tipo"] != "anulacion":
            raise AlsaError("Esa anulacion no existe o ha caducado (12 min). Vuelve a prepararla.")
        page = p["page"]
        try:
            await page.goto(p["url_final"], wait_until="domcontentloaded", timeout=60000)
            ok = parsers.cancellation_succeeded(await page.content())
        finally:
            self._pendientes.pop(pid, None)
            await self.navegador.close_page(page)
        res = p["resumen"]
        if not ok:
            return {"anulado": False, "aviso": "No pude confirm la anulacion. Compruebalo en la web antes de repetir."}
        self.storage.mark_canceled(res["localizador"])
        return {"anulado": True, "localizador": res["localizador"], "trayecto": res["trayecto"],
                "fecha": res["fecha"], "importe_devuelto_eur": res["importe_a_devolver_eur"]}

    # ------------------------------------------------------------ purchase (two phases)
    async def prepare_purchase(self, origen, destino, fecha, hora):
        await self._cleanup_expired()
        datos = self._personal_data()
        f = P.parse_date(fecha).strftime(P.FORMATO_FECHA)
        page, token, lista, tab = await self._open_journey_search(origen, destino, f)
        try:
            viajes = lista.get("journeys", [])
            j = next((x for x in viajes if x.get("departureTime") == hora), None)
            if not j:
                raise AlsaError(f"No hay journey a las {hora}. Salidas: "
                                + ", ".join(x.get("departureTime", "?") for x in viajes))
            if j.get("canBeSold") != "V":
                raise AlsaError("Ese journey no esta a la venta.")
            tarifa = j["fares"][0]
            r = await fetch_json(page, tab, P.resource_url("UpdateJourneySelectionResource", {
                "outwardJourney": j["index"], "outwardFare": tarifa["index"], "outwardPackageFare": "",
                "returnJourney": -1, "returnFare": -1, "returnPackageFare": ""}))
            if r["status"] != 200 or not r["json"] or "jsonCart" not in r["json"]:
                raise AlsaError(f"Fallo al seleccionar el journey: {r['status']} {r['texto'] or str(r['json'])[:200]}")
            await page.goto(P.action_url("Step2Action", token), wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            await page.goto(P.action_url("Step3Action", token), wait_until="domcontentloaded", timeout=TIMEOUT_MS)
            total = None
            desc = P.discount_payload(datos)
            if desc:
                r = await fetch_json(page, tab, P.resource_url("UpdateDiscountsResource", paso3=True), "POST", desc)
                jj = r["json"]
                if r["status"] != 200 or not jj:
                    raise AlsaError(f"Fallo al aplicar el descuento: {r['status']} {r['texto']}")
                if not (jj.get("discountValidation") or {}).get("discountValid", False):
                    raise AlsaError("El descuento no es valido: " + str(jj.get("discountValidation")))
                total = float(jj["cartAndPayments"]["cart"]["totalAmount"])
        except Exception:
            await self.navegador.close_page(page)
            raise

        clave = self.storage.journey_key(origen, destino, f, hora)
        for k in [k for k, p in self._pendientes.items() if p.get("clave") == clave]:
            await self.navegador.close_page(self._pendientes.pop(k)["page"])
        pid = uuid.uuid4().hex[:8]
        ya = clave in self.storage.read_purchase_history()
        se_puede, aviso = self.politica.evaluate_purchase(total, ya)
        resumen = {"id_compra": pid, "ruta": f"{self.catalogo.resolve(origen)[1]} -> {self.catalogo.resolve(destino)[1]}",
                   "fecha": f, "salida": j["departureTime"], "llegada": j["arrivalTime"],
                   "tarifa": tarifa["fareName"], "precio_base_eur": tarifa["price"],
                   "total_a_pagar_eur": total, "ya_comprado": ya, "se_puede_comprar": se_puede}
        if aviso:
            resumen["aviso"] = aviso
        self._pendientes[pid] = {"tipo": "compra", "page": page, "token": token, "clave": clave,
                                 "resumen": resumen, "datos": datos, "creado": time.time()}
        return resumen

    async def confirm_purchase(self, pid):
        await self._cleanup_expired()
        p = self._pendientes.get(pid)
        if not p or p["tipo"] != "compra":
            raise AlsaError("Esa compra no existe o ha caducado (12 min). Vuelve a prepararla.")
        res = p["resumen"]
        if self.politica.evitar_duplicados and p["clave"] in self.storage.read_purchase_history():
            raise AlsaError("Ese journey ya se compro desde este programa.")
        if not self.politica.is_total_allowed(res["total_a_pagar_eur"]):
            raise AlsaError("No compro: el total no es 0,00 EUR.")
        page = p["page"]
        try:
            cuerpo = json.dumps(P.payment_payload(p["datos"]), ensure_ascii=False)
            await page.evaluate(
                """([url, cuerpo]) => {
                    const f = document.createElement("form"); f.method = "post"; f.action = url;
                    const i = document.createElement("input"); i.type = "hidden";
                    i.name = "processPaymentData"; i.value = cuerpo; f.appendChild(i);
                    document.body.appendChild(f); f.submit();
                }""", [P.action_url("ProcessPaymentAction", p["token"]), cuerpo])
            await page.wait_for_url(re.compile(r"SummaryRender"), timeout=60000)
            await page.wait_for_load_state("domcontentloaded")
            ok, loc = parsers.purchase_succeeded(await page.content())
        finally:
            self._pendientes.pop(pid, None)
            await self.navegador.close_page(page)
        if not ok:
            return {"comprado": False, "aviso": "No pude confirm la compra. Revisa tu email y tu cuenta antes de repetir."}
        self.storage.record_purchase(p["clave"])
        self.storage.save_ticket({"localizador": loc, "ruta": res["ruta"], "fecha": res["fecha"],
                                      "salida": res["salida"], "llegada": res["llegada"],
                                      "comprado": datetime.now().isoformat(timespec="minutes")})
        return {"comprado": True, "localizador": loc, **{k: res[k] for k in ("ruta", "fecha", "salida")}}



