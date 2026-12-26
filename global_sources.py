"""Lecturas públicas para EWS Global. Fallas o datos viejos nunca equivalen a cero."""

import gzip
import re
import io
import csv
import datetime as dt
import email.utils
import json
import math
import statistics
import time
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from ews_signals import UA, IODA, FA, fresh, internet
import ews_signals as legacy

EU = dict(
    DE="Alemania",
    FR="Francia",
    GB="Reino Unido",
    ES="España",
    IT="Italia",
    NL="Países Bajos",
    CH="Suiza",
    SE="Suecia",
    PL="Polonia",
)
AIR = dict(
    JFK="KJFK", ATL="KATL", ORD="KORD", LHR="EGLL", FRA="EDDF", CDG="LFPG", Mundo=""
)
CLOUD = {
    "AWS": "https://health.aws.amazon.com/health/status",
    "Azure": "https://azure.status.microsoft/en-us/status/",
    "Google Cloud": "https://status.cloud.google.com/",
    "Cloudflare": "https://www.cloudflarestatus.com/",
}
GRID = {
    "Francia": "https://www.rte-france.com/eco2mix/la-consommation-delectricite-en-france",
    "Alemania": "https://www.smard.de/home",
    "California": "https://www.caiso.com/todays-outlook/demand",
    "Nueva York": "https://www.nyiso.com/real-time-dashboard",
}
JETS = "https://ews.kylemcdonald.net/"
US_AIR = {"JFK", "ATL", "ORD"}


@dataclass
class Reading:
    sector: str
    label: str
    level: int
    detail: str
    links: tuple = ()
    guid: str = ""


def get(url, max_age=1800):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept-Language": "en", "Accept-Encoding": "gzip"},
    )
    with urllib.request.urlopen(req, timeout=12) as response:
        date = email.utils.parsedate_to_datetime(response.headers["Date"])
        fresh(
            date.timestamp() - int(response.headers.get("Age", 0)), time.time(), max_age
        )
        data = response.read(12_000_001)
        if len(data) > 12_000_000:
            raise ValueError("respuesta excesiva")
        if data.startswith(b"\x1f\x8b"):
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as compressed:
                data = compressed.read(12_000_001)
            if len(data) > 12_000_000:
                raise ValueError("respuesta descomprimida excesiva")
        if data.startswith((b"\xfe\xff", b"\xff\xfe")):
            return data.decode("utf-16")
        return data.decode("utf-8-sig")


def network(code, now):
    url = IODA + code + f"?from={now-604800}&until={now}&datasource=ping-slash24"
    drop, _ = internet(json.loads(get(url)), code, now)
    return Reading(
        "Internet",
        EU[code],
        3 if drop >= 20 else 2 if drop >= 10 else 1,
        f"{-drop:+.1f}% de redes que responden vs mediana 7 días",
        (
            f"https://ioda.inetintel.cc.gatech.edu/country/{code}",
            f"https://radar.cloudflare.com/{code.lower()}/outage-center",
        ),
    )


def power_rows(zone, now):
    if zone == "Francia":
        url = (
            "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets/"
            "eco2mix-national-tr/records?where=consommation%20is%20not%20null&order_by=date_heure%20desc&limit=12"
        )
        for r in json.loads(get(url))["results"]:
            yield dt.datetime.fromisoformat(r["date_heure"]).timestamp(), r[
                "consommation"
            ], r["prevision_j1"]
    elif zone == "Alemania":
        today = dt.datetime.fromtimestamp(now - 5400, ZoneInfo("Europe/Berlin"))
        monday = (today - dt.timedelta(days=today.weekday())).replace(
            hour=0, minute=0, second=0
        )

        def series(n):
            url = f"https://www.smard.de/app/chart_data/{n}/DE/{n}_DE_quarterhour_{int(monday.timestamp())}000.json"
            return dict(json.loads(get(url, 86400))["series"])

        ref = series(411)
        for k, v in series(410).items():
            yield k / 1000, v, ref.get(k)
    elif zone == "California":
        today = dt.datetime.fromtimestamp(now, ZoneInfo("America/Los_Angeles"))
        for row in csv.DictReader(
            get("https://www.caiso.com/outlook/current/demand.csv").splitlines()
        ):
            if row["Current demand"] and row["Day ahead forecast"]:
                h, m = map(int, row["Time"].split(":"))
                yield today.replace(hour=h, minute=m, second=0).timestamp(), float(
                    row["Current demand"]
                ), float(row["Day ahead forecast"])
    else:
        day = dt.datetime.fromtimestamp(
            now - 900, ZoneInfo("America/New_York")
        ).strftime("%Y%m%d")

        def rows(kind):
            url = f"https://mis.nyiso.com/public/csv/{kind}/{day}{kind}.csv"
            return csv.DictReader(
                get(url, 86400 if kind == "isolf" else 1800).splitlines()
            )

        ref = {r["Time Stamp"]: float(r["NYISO"]) for r in rows("isolf")}
        loads = {}
        for r in rows("pal"):
            stamp = dt.datetime.strptime(r["Time Stamp"], "%m/%d/%Y %H:%M:%S")
            stamp = stamp.replace(
                tzinfo=dt.timezone(
                    dt.timedelta(hours={"EST": -5, "EDT": -4}[r["Time Zone"]])
                )
            )
            loads.setdefault(stamp.timestamp(), {})[r["Name"]] = float(r["Load"])
        for k, values in loads.items():
            if len(values) == 11:
                hour = dt.datetime.fromtimestamp(
                    k, ZoneInfo("America/New_York")
                ).strftime("%m/%d/%Y %H:00")
                yield k, sum(values.values()), ref.get(hour)


def demand(zone, now):
    rows = sorted(
        (k, 100 * (a / b - 1))
        for k, a, b in power_rows(zone, now)
        if k <= now
        and a is not None
        and b
        and a >= 0
        and b > 0
        and math.isfinite(a / b)
    )
    latest, previous = rows[-1], rows[-2]
    fresh(latest[0], now, 7200 if zone == "Alemania" else 3600)
    if latest[0] - previous[0] > 1800:
        raise ValueError("intervalos discontinuos")
    level = 3 if max(previous[1], latest[1]) <= -20 else 2 if latest[1] <= -10 else 1
    alt = (
        "https://transparency.entsoe.eu/"
        if zone in EU.values()
        else "https://www.eia.gov/electricity/gridmonitor/"
    )
    return Reading(
        "Electricidad",
        zone,
        level,
        f"demanda {latest[1]:+.1f}% vs prevista ({int((now-latest[0])/60)} min de antigüedad)",
        (GRID[zone], alt),
    )


def flight_level(pct):
    if not 0 <= pct <= 100:
        raise ValueError("porcentaje inválido")
    return 5 if pct > 50 else 4 if pct > 40 else 3 if pct > 25 else 2 if pct >= 5 else 1


def airport_rate(page, icao, direction):
    if f'id="{direction}-cancel-table"' not in page or "Cancelled" not in page:
        raise ValueError("tabla de cancelaciones ausente")
    found = []
    for row in page.split("</tr>"):
        if f"/airport/{icao}/cancelled_{direction}" not in row:
            continue
        cells = re.findall(r"<td\b[^>]*>\s*([^<]*)\s*</td>", row)
        if (
            len(cells) < 2
            or not re.fullmatch(r"[0-9,]+", cells[0])
            or not re.fullmatch(r"\d+(?:\.\d+)?%", cells[1])
        ):
            raise ValueError("formato de cancelaciones")
        pct = float(cells[1][:-1])
        if pct > 100 or (pct and not int(cells[0].replace(",", ""))):
            raise ValueError("porcentaje inconsistente")
        found.append(pct)
    if len(found) != 1:
        raise ValueError("falta fila única del aeropuerto")
    return found[0]


def flight(code, now):
    if code == "Mundo":
        n, _ = legacy.cancellations(get(FA), code, AIR)
        return Reading(
            "Aviación", code, 1, f"{n} cancelaciones mundiales (informativo)", (FA,)
        )
    icao = AIR[code]
    rates = []
    for direction in ("origin", "destination"):
        board = f"https://www.flightaware.com/ajax/airport/cancelled_count.rvt?type={direction}&timePeriod=today&airportFilter={icao}"
        rates.append(airport_rate(get(board), icao, direction))
    departure, arrival = rates
    alt = (
        "https://nasstatus.faa.gov/"
        if code in US_AIR
        else "https://www.eurocontrol.int/performance/live.html"
    )
    return Reading(
        "Aviación",
        code,
        flight_level(max(rates)),
        f"salidas {departure:g}% · llegadas {arrival:g}%",
        (FA + "/" + icao, alt),
    )


def cloud(name, now):
    link = CLOUD[name]
    if name == "Cloudflare":
        incidents = json.loads(get(link + "api/v2/incidents/unresolved.json"))[
            "incidents"
        ]
        major = any(i["impact"] in ("critical", "major") for i in incidents)
    elif name == "Azure":
        root = ET.fromstring(get(link + "feed/"))
        if root.findtext("./channel/title") != "Azure Status":
            raise ValueError("formato Azure")
        incidents = [
            i
            for i in root.findall("./channel/item")
            if 0
            <= now
            - email.utils.parsedate_to_datetime(i.findtext("pubDate")).timestamp()
            < 86400
            and not (i.findtext("title") or "")
            .lower()
            .startswith(("resolved", "mitigated", "post incident"))
        ]
        major = bool(incidents)
    elif name == "AWS":
        incidents = json.loads(
            get("https://health.aws.amazon.com/public/currentevents")
        )
        if not isinstance(incidents, list) or not all(
            isinstance(x, dict) for x in incidents
        ):
            raise ValueError("formato AWS")
        starts = [int(item["date"]) for item in incidents]
        if any(ts <= 0 or ts > now + 300 for ts in starts):
            raise ValueError("fecha AWS")
        major = any(now - ts < 86400 for ts in starts)
        return Reading(
            "Nube",
            name,
            3 if major else 2 if incidents else 1,
            f"{len(incidents)} avisos vigentes, "
            f"{sum(now - ts < 86400 for ts in starts)} iniciados en 24 h",
            (link,),
        )
    else:
        data = json.loads(get(link + "incidents.json"))
        if not isinstance(data, list) or not data:
            raise ValueError("formato Google")
        incidents = [
            i
            for i in data
            if i.get("begin") and not i.get("end") and i.get("status") != "RESOLVED"
        ]
        major = any(
            i.get("severity") == "high" or i.get("status") == "SERVICE_OUTAGE"
            for i in incidents
        )
    return Reading(
        "Nube",
        name,
        3 if major else 2 if incidents else 1,
        f"{len(incidents)} avisos públicos"
        + (" en 24 h" if name == "Azure" else " activos"),
        (link,),
    )


def jets(now):
    root = ET.fromstring(get(JETS + "rss.xml", 86400))
    if root.find("channel") is None:
        raise ValueError("RSS inválido")
    item = root.find("./channel/item")
    if item is None:
        return Reading("Aviación", "Jets", 1, "sin eventos en RSS")
    ts = email.utils.parsedate_to_datetime(item.findtext("pubDate")).timestamp()
    if ts > now + 300:
        raise ValueError("fecha futura")
    guid = item.findtext("guid") or item.findtext("pubDate")
    active = now - ts <= 3600
    return Reading(
        "Aviación",
        "Jets",
        3 if active else 1,
        (
            "nuevo evento EWS 5/5 en la última hora"
            if active
            else "sin evento reciente de nivel 5"
        ),
        (JETS, "https://www.flightradar24.com/"),
        guid if active else "",
    )


def sources():
    yield "Aviación", "Jets", jets
    for group, labels, fn in [
        ("Nube", CLOUD, cloud),
        ("Electricidad", GRID, demand),
        ("Internet", EU, network),
        ("Aviación", AIR, flight),
    ]:
        for key in labels:
            yield group, EU.get(key, key), lambda now, k=key, f=fn: f(k, now)
