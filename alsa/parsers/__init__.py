"""Pure parsers for Alsa HTML and JSON responses.

If Alsa changes its website, update these parsers. Tests use sample fragments to detect changes.
Fields prefixed with '_' are internal and are not shown to the model."""
import html as _html
import re


def plain_text(h):
    """Convert HTML to text without tags, scripts, or repeated whitespace."""
    h = re.sub(r"<(script|style).*?</\1>", " ", h, flags=re.S)
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


def parse_ticket_results(html):
    """Parse tickets from the Change and Cancellation results page."""
    m = re.search(r"<table.*?</table>", html, re.S)
    if not m:
        return []
    out = []
    for fila in re.findall(r"<tr[^>]*data-test-id=\"ticketContainer\".*?</tr>", m.group(0), re.S):
        txt = plain_text(fila)
        href = re.search(r'href="([^"]*voidTicketActionNavegalia[^"]*)"', fila)
        pos = re.search(r"_pos=(\d*)", href.group(1)) if href else None
        num = re.search(r"Num\. billete\s+([0-9A-Za-z\-]+)", txt)
        fecha = re.search(r"(\d{2}/\d{2}/\d{4})", txt)
        hora = re.search(r"(\d{2}:\d{2})", txt)
        loc = re.search(r'data-test-locator="([^"]+)"', fila)
        lugares = re.search(r"<td>\s*([^<>]+?)\s*<br\s*/?>\s*([^<>]+?)\s*<br", fila)
        out.append({"localizador": loc.group(1) if loc else None,
                    "num_billete": num.group(1) if num else None,
                    "trayecto": f"{lugares.group(1).strip()} -> {lugares.group(2).strip()}" if lugares else None,
                    "fecha": fecha.group(1) if fecha else None, "hora": hora.group(1) if hora else None,
                    "anulado": "Anulado" in txt,
                    "se_puede_anular": bool(href) and "Anulado" not in txt,
                    "pos": pos.group(1) if pos else None,
                    "_href_anular": _html.unescape(href.group(1)) if href else None})
    return out


def parse_cancellation_page(html):
    """Parse the cancellation preview URL and refund amount."""
    url = re.search(r'data-href="([^"]*cancellationTicketAction[^"]*)"', html)
    imp = re.search(r'data-test-id="totalRefund"[^>]*renderDecimalPrice\(([\d.]+)\)', html)
    return {"url_final": _html.unescape(url.group(1)) if url else None,
            "importe_a_devolver_eur": float(imp.group(1)) if imp else None}


def parse_upcoming_tickets(html):
    """Parse upcoming trips shown on the home page during a logged-in session."""
    items = re.findall(
        r'<a href="[^"]*/info\?localizador=([0-9a-zA-Z]+)&amp;documentNumber=([^"&]*)">\s*'
        r'<strong class="busplus-next-journeys__date[^>]*>([^<]+)</strong>\s*'
        r'<strong class="busplus-next-journeys__text">\s*'
        r'<span class="busplus-next-journeys__name">([^<]+)</span>\s*<span class="dash">-</span>\s*'
        r'<span class="busplus-next-journeys__name">([^<]+)</span>', html)
    return [{"localizador": loc, "fecha": f.strip(), "origen": _html.unescape(o).strip(),
             "destino": _html.unescape(d).strip(), "_doc": doc} for loc, doc, f, o, d in items]


def parse_ticket_info(datos):
    """Parse ticket segments without personal data."""
    out = []
    for t in datos if isinstance(datos, list) else [datos]:
        for clave, nombre in (("outwardLegsData", "ida"), ("returnLegsData", "vuelta")):
            for leg in t.get(clave) or []:
                j = leg.get("journey") or {}
                bus = leg.get("bus") or {}
                out.append({"tramo": nombre, "origen": j.get("originName"), "destino": j.get("destinationName"),
                            "fecha": j.get("departureDateStrGeneral"), "salida": j.get("departureTime"),
                            "llegada": j.get("arrivalTime"),
                            "asiento": bus.get("assignedSeatNumber") if bus.get("isNumbered") else None,
                            "tarifa": j.get("fareName") or None,
                            "condiciones": j.get("fareConditions") or None})
    return out


def parse_journeys(lista):
    """Parse GetJourneyListResource JSON into journeys used by the rest of the app.

    a_la_venta: Alsa marks canBeSold == 'V' when a journey is available; an unavailable warning means sold out.
    """
    return [{"salida": j.get("departureTime"), "llegada": j.get("arrivalTime"),
             "precio_eur": (j.get("fares") or [{}])[0].get("price"),
             "tarifa": (j.get("fares") or [{}])[0].get("fareName"),
             "transbordos": j.get("transfersNumber"),
             "a_la_venta": j.get("canBeSold") == "V",
             "aviso": j.get("warning") or None} for j in lista.get("journeys", [])]


def cancellation_succeeded(html):
    return "La anulación ha finalizado con éxito" in plain_text(html)


def purchase_succeeded(html):
    """Parse the final purchase page and return success plus an optional booking reference."""
    loc = re.search(r'"localizador"\s*:\s*"([^"]+)"', html.replace("\\x22", '"').replace('\\"', '"'))
    return ("Gracias por su compra" in html or bool(loc)), (loc.group(1) if loc else None)
