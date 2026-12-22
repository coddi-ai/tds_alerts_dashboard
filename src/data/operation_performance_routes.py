"""Operación y rendimiento > Recorridos: what one or several trucks did before or after a given hour.

Ported from GPS Analytics' prototype (gps_analytics/tablero/recorridos.py). It reads the OP-PE silver signals
the dashboard already syncs (`<client>/silver/WeekNNYearYYYY/senales.parquet`, one signal every ~5 s in local
mine time), filtered by truck and time window, so a query reads a few thousand rows (< 0.1 s), never the whole
file. Each point takes the load state of its pass (silver `pasadas`: loaded or empty); the window brings the
stops GPS Analytics classified (`<client>/gps_analytics/detenciones/WeekNNYearYYYY.parquet`: loading,
dumping, waiting, other).

Window: `hora` and `horizonte_min`. A positive horizon shows what the truck did **from** that hour; a
negative one, what it did **up to** that hour. Limits: 24 h and 8 trucks per query.

Payload (only where silver signals carry `payload_t`, today CDA): onboard weighing in tonnes. A **trip** runs
from when the payload rises from 0 (load) until it drops back to 0 (dump); its tonnage is the value latched
before dumping. The material moved in the window is the sum of the trips dumped inside it.
"""
from __future__ import annotations

import re
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq

from src.data import operation_performance as op

HORIZONTE_MAX_MIN = 24 * 60
EQUIPOS_MAX = 8
PUNTOS_MAX = 6000          # por camión; sobre esto se toma uno de cada k puntos (las detenciones vienen aparte)
CORTE_S = 90               # un hueco de señal mayor a esto corta la línea (no se une con una recta)
VEL_MOVIMIENTO = 2.0       # km/h; bajo esto el camión cuenta como detenido (misma regla que P02)
ESTADOS = {"cargado": 1, "vacío": 2}   # 0: sin dato o fuera de una pasada
PAYLOAD_CARGADO_T = 20.0  # sobre esto el camión va cargado (el pesaje vacío marca 0 t)
HORA_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$")
# What a truck does at each moment, in the order it is drawn. The stops keep GPS Analytics' type.
MOVIENDO = ("cargado", "vacio", "movimiento")
DETENCIONES = ("carga", "descarga", "espera", "otra")
TIPOS = MOVIENDO + DETENCIONES + ("detenido",)
IMPRODUCTIVO = ("espera", "otra", "detenido")     # stopped, and neither loading nor dumping
CARPETA_RE = re.compile(r"^Week(\d{2})Year(\d{4})$")


class ConsultaInvalida(ValueError):
    pass


def _haversine_m(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6_371_000 * 2 * np.arcsin(np.sqrt(a))


def ventana(hora, horizonte_min):
    """(desde, hasta) en hora local. Horizonte positivo: desde la hora hacia adelante; negativo: hasta la hora."""
    if not isinstance(hora, str) or not HORA_RE.match(hora):
        raise ConsultaInvalida("hora debe tener el formato AAAA-MM-DDTHH:MM")
    try:
        start = pd.Timestamp(hora)
        minutes = float(horizonte_min)
    except (ValueError, TypeError) as exc:
        raise ConsultaInvalida("hora u horizonte no válidos") from exc
    if not np.isfinite(minutes) or minutes == 0 or abs(minutes) > HORIZONTE_MAX_MIN:
        raise ConsultaInvalida(f"el horizonte debe estar entre -{HORIZONTE_MAX_MIN} y {HORIZONTE_MAX_MIN} minutos, distinto de 0")
    end = start + pd.Timedelta(minutes=minutes)
    return (start, end) if minutes > 0 else (end, start)


class Recorridos:
    """Trajectories of one client: the silver weeks with signals (time span and trucks of each) and the
    queries over them. One instance per client and data root (`routes_for`)."""

    def __init__(self, client: str, root=None):
        self.client = client
        self.base = op.client_root(client, root)
        self.plata = self.base / op.SILVER
        self.stops_dir = self.base / "gps_analytics" / "detenciones"
        self._index = None
        self._lock = threading.Lock()

    # --- índice de semanas: rango de tiempo y camiones de cada archivo de señales ----------------------
    def index(self):
        with self._lock:
            if self._index is None:
                self._index = self._build_index()
            return self._index

    def _build_index(self):
        weeks = []
        if not self.plata.is_dir():
            return weeks
        for folder in sorted(self.plata.iterdir()):
            match = CARPETA_RE.match(folder.name)
            path = folder / "senales.parquet"
            if not match or not path.is_file():
                continue
            meta = pq.ParquetFile(path)
            col = meta.schema_arrow.get_field_index("t")
            mins, maxs = [], []
            for i in range(meta.metadata.num_row_groups):
                stats = meta.metadata.row_group(i).column(col).statistics
                if stats is not None and stats.has_min_max:
                    mins.append(pd.Timestamp(stats.min)); maxs.append(pd.Timestamp(stats.max))
            units = pq.read_table(path, columns=["unidad"]).column("unidad")
            weeks.append(dict(carpeta=folder.name, semana=f"{match.group(2)}-W{match.group(1)}", ruta=path,
                              payload="payload_t" in meta.schema_arrow.names,
                              desde=min(mins) if mins else None, hasta=max(maxs) if maxs else None,
                              unidades=sorted(str(u) for u in pc.unique(units).to_pylist() if u is not None)))
        return weeks

    def rango(self) -> dict:
        """First and last signal, weeks and trucks with signals ({} without silver signals)."""
        valid = [w for w in self.index() if w["desde"] is not None]
        if not valid:
            return {}
        return dict(
            desde=min(w["desde"] for w in valid).isoformat(timespec="seconds"),
            hasta=max(w["hasta"] for w in valid).isoformat(timespec="seconds"),
            semanas=[dict(carpeta=w["carpeta"], desde=w["desde"].isoformat(timespec="seconds"),
                          hasta=w["hasta"].isoformat(timespec="seconds")) for w in valid],
            unidades=sorted({u for w in valid for u in w["unidades"]}, key=_natural))

    def activos(self, hora, horizonte_min) -> pd.Series:
        """Signals with a valid position of each truck in the window, the most first: which trucks are worth asking for."""
        start, end = ventana(hora, horizonte_min)
        found = [pd.read_parquet(w["ruta"], columns=["unidad", "lat", "lon", "gps_fresco"], filters=[("t", ">=", start), ("t", "<=", end)])
                 for w in self.index() if w["desde"] is not None and w["desde"] <= end and w["hasta"] >= start]
        found = [f.loc[f["lat"].notna() & f["lon"].notna() & f["gps_fresco"].fillna(True).astype(bool), "unidad"] for f in found]
        return pd.concat(found).astype(str).value_counts() if found else pd.Series(dtype=int)

    def sugerencia(self, desde, hasta, hora, horizonte_min, unidad=None):
        """(day, trucks) to open with: the last day of the span with, in that window, at least half of the trucks of
        its busiest day; up to EQUIPOS_MAX trucks, the asked one and then those with the most signals."""
        days = [d.date() for d in pd.date_range(pd.Timestamp(desde).normalize(), pd.Timestamp(hasta).normalize())]
        active = {d: self.activos(f"{d.isoformat()}T{hora}", horizonte_min) for d in days}
        most = max((len(a) for a in active.values()), default=0)
        if not most:
            return None, []
        day = max(d for d, a in active.items() if 2 * len(a) >= most)
        units = active[day].index.tolist()
        units.sort(key=lambda u: u != unidad)                      # stable: the asked truck first, then by signals
        return day, sorted(units[:EQUIPOS_MAX], key=_natural)

    # --- consulta ------------------------------------------------------------------------------------
    def consultar(self, unidades, hora, horizonte_min):
        weeks = self.index()
        if not weeks:
            raise ConsultaInvalida("sin señales de plata para este cliente")
        known = {u for w in weeks for u in w["unidades"]}
        unidades = [u for u in dict.fromkeys(unidades) if u]
        if not unidades:
            raise ConsultaInvalida("elige al menos un equipo")
        if len(unidades) > EQUIPOS_MAX:
            raise ConsultaInvalida(f"máximo {EQUIPOS_MAX} equipos por consulta")
        unknown = [u for u in unidades if u not in known]
        if unknown:
            raise ConsultaInvalida(f"equipos sin señales: {', '.join(unknown[:5])}")
        start, end = ventana(hora, horizonte_min)
        hits = [w for w in weeks if w["desde"] is not None and w["desde"] <= end and w["hasta"] >= start]

        signals, passes, stops = [], [], []
        for w in hits:
            filters = [("unidad", "in", unidades), ("t", ">=", start), ("t", "<=", end)]
            cols = ["unidad", "t", "lat", "lon", "vel_kmh", "gps_fresco", "salto_gps"] + (["payload_t"] if w["payload"] else [])
            signals.append(pd.read_parquet(w["ruta"], columns=cols, filters=filters))
            pas = w["ruta"].parent / "pasadas.parquet"
            if pas.is_file():
                passes.append(pd.read_parquet(pas, columns=["unidad", "t0", "t1", "estado"],
                                              filters=[("unidad", "in", unidades), ("t0", "<=", end), ("t1", ">=", start)]))
            det = self.stops_dir / f"{w['carpeta']}.parquet"
            if det.is_file():
                stops.append(pd.read_parquet(det, columns=["unidad", "inicio", "fin", "segundos", "lat", "lon", "tipo", "espera_s"],
                                             filters=[("unidad", "in", unidades), ("inicio", "<=", end), ("fin", ">=", start)]))
        signals = pd.concat(signals, ignore_index=True) if signals else pd.DataFrame(columns=["unidad", "t", "lat", "lon", "vel_kmh"])
        passes = pd.concat(passes, ignore_index=True) if passes else pd.DataFrame(columns=["unidad", "t0", "t1", "estado"])
        stops = pd.concat(stops, ignore_index=True) if stops else pd.DataFrame(columns=["unidad", "inicio", "fin", "segundos", "lat", "lon", "tipo", "espera_s"])

        equipos = [self._truck(u, signals[signals.unidad.eq(u)], passes[passes.unidad.eq(u)], stops[stops.unidad.eq(u)], start)
                   for u in unidades]
        return dict(cliente=self.client, payload=any(w["payload"] for w in hits), hora=pd.Timestamp(hora).isoformat(timespec="seconds"), horizonte_min=float(horizonte_min),
                    desde=start.isoformat(timespec="seconds"), hasta=end.isoformat(timespec="seconds"),
                    semanas=[w["semana"] for w in hits], equipos=equipos)

    def _truck(self, unit, sig, passes, stops, start):
        sig = sig.dropna(subset=["lat", "lon", "t"]).sort_values("t").drop_duplicates("t")
        if "gps_fresco" in sig:
            sig = sig[sig.gps_fresco.fillna(True).astype(bool)]
        if sig.empty:
            return dict(unidad=unit, puntos=0, resumen=None, t=[], lat=[], lon=[], v=[], estado=[], corte=[], detenciones=[])
        t = sig.t.to_numpy()
        secs = (t - np.datetime64(start)).astype("timedelta64[ms]").astype(float) / 1000
        lat, lon = sig.lat.to_numpy(float), sig.lon.to_numpy(float)
        v = sig.vel_kmh.fillna(0).to_numpy(float)
        dt = np.r_[0, np.diff(secs)]
        jump = sig.salto_gps.fillna(False).to_numpy(bool) if "salto_gps" in sig else np.zeros(len(sig), bool)
        cut = (dt > CORTE_S) | jump
        step = np.r_[0, _haversine_m(lat[:-1], lon[:-1], lat[1:], lon[1:])]
        step[cut] = 0
        # tiempo de cada intervalo atribuido al punto que lo inicia; los huecos no cuentan como tiempo observado
        span = np.r_[np.diff(secs), 0]
        span[np.r_[cut[1:], False]] = 0
        moving = v >= VEL_MOVIMIENTO

        # estado de la pasada en cada punto (cargado / vacío / sin dato)
        state = np.zeros(len(sig), dtype=int)
        for p in passes.dropna(subset=["t0", "t1"]).itertuples():
            code = ESTADOS.get(p.estado, 0)
            if code:
                state[(t >= np.datetime64(p.t0)) & (t <= np.datetime64(p.t1))] = code

        observed = float(span.sum())
        resumen = dict(
            primera=pd.Timestamp(t[0]).isoformat(timespec="seconds"), ultima=pd.Timestamp(t[-1]).isoformat(timespec="seconds"),
            distancia_km=float(step.sum() / 1000), observado_min=observed / 60,
            movimiento_min=float(span[moving].sum() / 60), detenido_min=float(span[~moving].sum() / 60),
            cargado_min=float(span[state == 1].sum() / 60), vacio_min=float(span[state == 2].sum() / 60),
            vel_max_kmh=float(np.nanmax(v)), vel_media_mov_kmh=float(np.average(v[moving], weights=span[moving])) if span[moving].sum() > 0 else None,
            huecos=int(cut[1:].sum()))

        keep = np.arange(len(sig))
        if len(keep) > PUNTOS_MAX:   # se submuestrea, pero se conservan los cortes para no unir huecos
            k = int(np.ceil(len(keep) / PUNTOS_MAX))
            keep = np.union1d(keep[::k], np.r_[np.nonzero(cut)[0], len(sig) - 1])
        det = stops.sort_values("inicio")
        detenciones = [dict(inicio=pd.Timestamp(r.inicio).isoformat(timespec="seconds"), fin=pd.Timestamp(r.fin).isoformat(timespec="seconds"),
                            s=float((np.datetime64(r.inicio) - np.datetime64(start)) / np.timedelta64(1, "s")),
                            segundos=float(r.segundos), lat=float(r.lat), lon=float(r.lon), tipo=str(r.tipo),
                            espera_s=float(r.espera_s or 0)) for r in det.itertuples() if pd.notna(r.lat)]
        resumen["detenciones"] = {k: int(n) for k, n in det.tipo.value_counts().items()}
        extra = {}
        if "payload_t" in sig and sig.payload_t.notna().any():
            pay = sig.payload_t.to_numpy(float)
            viajes = trips(t, secs, lat, lon, pay, step, cut)
            dumped = [v for v in viajes if v["descarga"] is not None]
            resumen.update(viajes=len(dumped), toneladas=float(sum(v["toneladas"] for v in dumped)),
                           t_por_viaje=float(np.mean([v["toneladas"] for v in dumped])) if dumped else None,
                           t_por_hora=float(sum(v["toneladas"] for v in dumped) / (observed / 3600)) if observed > 0 else None,
                           cargado_al_cierre=bool(viajes and viajes[-1]["descarga"] is None))
            extra = dict(payload=[None if not np.isfinite(x) else round(float(x)) for x in pay[keep]], viajes=viajes)
        return dict(unidad=unit, puntos=int(len(sig)), resumen=resumen, **extra,
                    t=np.round(secs[keep], 1).tolist(), lat=np.round(lat[keep], 6).tolist(), lon=np.round(lon[keep], 6).tolist(),
                    v=np.round(v[keep], 1).tolist(), estado=state[keep].tolist(), corte=np.nonzero(cut[keep])[0].tolist(),
                    detenciones=detenciones)


def _natural(name):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", str(name))]


def trips(t, secs, lat, lon, payload, step, cut):
    """Viajes según el pesaje a bordo: tramos seguidos con payload >= PAYLOAD_CARGADO_T.

    Un hueco sin dato de payload hereda el último valor (el pesaje queda fijo mientras va cargado). Cada viaje
    trae carga y descarga (hora, segundo de la ventana y posición; None si cae fuera de la ventana), toneladas
    (valor fijo antes de descargar), minutos y km cargado.
    """
    pay = pd.Series(payload).ffill().to_numpy(float)
    loaded = np.nan_to_num(pay, nan=0.0) >= PAYLOAD_CARGADO_T
    out = []
    i, n = 0, len(loaded)
    while i < n:
        if not loaded[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and loaded[j + 1]:
            j += 1
        starts_inside = i > 0                    # si ya venía cargado al abrir la ventana, la carga fue antes
        ends_inside = j < n - 1                  # si sigue cargado al cerrar, la descarga es después
        tail = pay[max(i, j - 5): j + 1]
        tons = float(np.nanmedian(tail)) if np.isfinite(tail).any() else float("nan")
        def event(k):
            return dict(hora=pd.Timestamp(t[k]).isoformat(timespec="seconds"), s=float(secs[k]), lat=float(lat[k]), lon=float(lon[k]))
        out.append(dict(carga=event(i) if starts_inside else None, descarga=event(j) if ends_inside else None,
                        toneladas=round(tons, 1), min_cargado=float((secs[j] - secs[i]) / 60),
                        km_cargado=float(step[i + 1: j + 1].sum() / 1000)))
        i = j + 1
    return out


def _tipo(e: dict, i: int) -> str:
    s = e["t"][i]
    for d in e["detenciones"]:
        if d["s"] <= s <= d["s"] + d["segundos"]:
            return d["tipo"] if d["tipo"] in DETENCIONES else "otra"
    if e["v"][i] < VEL_MOVIMIENTO:
        return "detenido"
    return {1: "cargado", 2: "vacio"}.get(e["estado"][i], "movimiento")


def intervalos(result) -> pd.DataFrame:
    """What each truck did, one row per stretch of the same kind (TIPOS): `unidad`, `tipo`, `inicio` (s of the
    window) and `segundos`. A signal gap belongs to no stretch."""
    rows = []
    for e in (result or {}).get("equipos", []):
        t, cuts, n = e["t"], set(e["corte"]), len(e["t"])
        if not n:
            continue
        first, kind = 0, _tipo(e, 0)
        for i in range(1, n + 1):
            new = _tipo(e, i) if i < n else None
            if new != kind or i in cuts:
                end = t[i] if i < n and i not in cuts else t[i - 1]
                if end > t[first]:
                    rows.append((e["unidad"], kind, t[first], end - t[first]))
                first, kind = i, new
    return pd.DataFrame(rows, columns=["unidad", "tipo", "inicio", "segundos"])


def uso_del_tiempo(result, stretches=None) -> pd.DataFrame:
    """Per truck with signal: minutes of each kind, minutes with signal (`total`), those stopped without loading or
    dumping (`improductivo`) and their share (`parte`); the largest share first. `suficiente`: a quarter of the
    window or more with signal, so its share can be compared."""
    stretches = intervalos(result) if stretches is None else stretches
    if stretches.empty:
        return pd.DataFrame()
    out = (stretches.pivot_table(index="unidad", columns="tipo", values="segundos", aggfunc="sum", fill_value=0)
           .reindex(columns=list(TIPOS), fill_value=0) / 60)
    out["total"] = out[list(TIPOS)].sum(axis=1)
    out["improductivo"] = out[list(IMPRODUCTIVO)].sum(axis=1)
    out["parte"] = out["improductivo"] / out["total"]
    out["suficiente"] = out["total"] >= 0.25 * abs(result["horizonte_min"])
    return out.reset_index().sort_values(["suficiente", "parte"], ascending=False).reset_index(drop=True)


@lru_cache(maxsize=8)
def _routes(client: str, root: str, stamp: float) -> Recorridos:
    return Recorridos(client, root or None)


def routes_for(client: str, root=None) -> Recorridos:
    """The client's trajectories, rebuilt when its silver folder changes (a new week synced)."""
    base = op.client_root(client, root) / op.SILVER
    try:
        stamp = base.stat().st_mtime
    except OSError:
        stamp = 0.0
    return _routes(str(client).lower(), str(root or ""), stamp)
