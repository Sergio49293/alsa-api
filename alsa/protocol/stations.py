"""Station catalog backed by stations.json and Alsa's station-list resources.

Unknown names are resolved against Alsa's origin list or the destinations available from an origin,
then saved to the configured catalog file."""
import json
import os
import unicodedata
from pathlib import Path

from errors import AlsaError

POR_DEFECTO = {"caceres": {"id": "337", "nombre": "Cáceres"},
               "moraleja": {"id": "1370", "nombre": "Moraleja"},
               "merida": {"id": "630", "nombre": "Mérida"}}


def normalize_station_name(texto):
    """Normalize accents, whitespace, and case in a station name."""
    t = unicodedata.normalize("NFD", str(texto).strip().lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


class StationCatalog:
    def __init__(self, datos=None, ruta=None):
        self._d = {normalize_station_name(k): v for k, v in (datos or POR_DEFECTO).items()}
        self._ruta = Path(ruta) if ruta else None

    @classmethod
    def from_file(cls, ruta):
        ruta = Path(ruta)
        if not ruta.exists():
            return cls(ruta=ruta)
        try:
            return cls(json.loads(ruta.read_text(encoding="utf-8")), ruta=ruta)
        except (OSError, ValueError) as e:
            raise AlsaError(f"{ruta}: no se puede leer el catalogo de estaciones ({e})")

    def resolve(self, nombre):
        """Return a station ID and display name, or raise AlsaError."""
        e = self._d.get(normalize_station_name(nombre))
        if not e:
            raise AlsaError(f"Estacion desconocida: {nombre}. Disponibles: {', '.join(self.names())}")
        return e["id"], e["nombre"]

    def names(self):
        return list(dict.fromkeys(v["nombre"] for v in self._d.values()))

    @staticmethod
    def find_in_list(nombre, estaciones):
        """Resolve a typed name against the station objects returned by Alsa."""
        objetivo = normalize_station_name(nombre)
        if not objetivo:
            return None
        candidatos = []
        for estacion in estaciones:
            candidatos.append((estacion, True))
            candidatos.extend((parada, False) for parada in estacion.get("stopsList", []))

        for estacion, es_ciudad in candidatos:
            if objetivo in {
                normalize_station_name(estacion.get("name", "")),
                normalize_station_name(estacion.get("simplifiedName", "")),
            }:
                nombre_visible = (estacion.get("simplifiedName") or estacion.get("name", "")) if es_ciudad else estacion.get("name", "")
                return str(estacion["id"]), nombre_visible

        coincidencias = []
        palabras = set(objetivo.split())
        for estacion, es_ciudad in candidatos:
            canonicos = [estacion.get("name", ""), estacion.get("simplifiedName", "")]
            if not es_ciudad or not estacion.get("stopsList"):
                canonicos.extend((estacion.get("priority", ""), estacion.get("nomovelia", "")))
            puntuacion = min((0 if objetivo in normalize_station_name(texto) else
                              1 if palabras and palabras.issubset(set(normalize_station_name(texto).split())) else 3
                              for texto in canonicos if texto), default=3)
            if puntuacion < 3:
                nombre_visible = (estacion.get("simplifiedName") or estacion.get("name", "")) if es_ciudad else estacion.get("name", "")
                coincidencias.append((puntuacion, str(estacion["id"]), nombre_visible))
        if coincidencias:
            coincidencias.sort(key=lambda c: (c[0], len(normalize_station_name(c[2]))))
            mejor_puntuacion = coincidencias[0][0]
            mejores = {c[1]: c for c in coincidencias if c[0] == mejor_puntuacion}
            if len(mejores) != 1:
                return None
            _, station_id, nombre_visible = next(iter(mejores.values()))
            return station_id, nombre_visible
        return None

    def remember(self, consulta, station_id, nombre):
        """Cache a resolved station and persist it when this catalog came from a file."""
        clave = normalize_station_name(consulta)
        valor = {"id": str(station_id), "nombre": nombre}
        self._d[clave] = valor
        if not self._ruta:
            return

        actuales = {}
        if self._ruta.exists():
            try:
                actuales = json.loads(self._ruta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                actuales = {}
        actuales[clave] = valor
        self._ruta.parent.mkdir(parents=True, exist_ok=True)
        temporal = self._ruta.with_name(self._ruta.name + ".tmp")
        temporal.write_text(json.dumps(actuales, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporal, self._ruta)


