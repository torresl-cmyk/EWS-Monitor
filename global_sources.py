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
AIR = dict(JFK="KJFK", ATL="KATL", ORD="KORD", LHR="EGLL", FRA="EDDF", CDG="LFPG")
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
    cloud_state: dict | None = None
    critical: bool = False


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


# Use explicit region codes first. A region in a recovery suggestion is not evidence
# of impact there. Do not interpret the English pronoun "us" as a country.
REGION = re.compile(
    r"\b(?:us|eu|europe|me|ap|sa|ca|af|asia|australia|northamerica|southamerica|il|mx|cn|africa|middleeast)-[a-z]+(?:-[a-z]+)*-?\d+\b",
    re.I,
)
LOCATIONS = {
    "EE.UU.": r"United States|USA|U\.S(?:\.A)?|East US(?: 2)?|West US(?: [23])?|(?:North |South |West )?Central US|US (?:East|West)|Virginia|California|Ohio|Oregon|Texas|Iowa|New York|Atlanta|Chicago|Seattle|Los Angeles|Dallas|Miami|Ashburn|San Jose|SFO|IAD|LAX|ORD|EWR|DFW|JFK|SEA|ATL",
    "Europa": r"Europe(?:an)?|UK|United Kingdom|England|Britain|Ireland|Dublin|London|Frankfurt|Germany|France|Paris|Spain|Madrid|Amsterdam|Netherlands|Poland|Warsaw|Italy|Milan|Sweden|Stockholm|Switzerland|Zurich|Norway|Finland|Belgium|Denmark|Austria|Portugal|LHR|FRA|CDG|AMS|MAD|DUB|WAW|MXP|ZRH",
}
OUTSIDE = r"Middle East|Bahrain|UAE|United Arab Emirates|Asia|Pacific|Canada|Australia|Singapore|South America|South Africa|Brazil|Japan|China|India|Africa|Mexico|Hong Kong|Korea|Indonesia|Taiwan|Malaysia|New Zealand|South America|Argentina|Chile|Dubai|Tokyo|Sydney|Toronto|Mumbai|APAC|LATAM"


def region_scope(location, headline):
    text = location or headline
    codes = set(c.lower() for c in REGION.findall(text))
    areas = {c for c in codes if c.startswith(("us-", "eu-", "europe-"))}
    world = bool(
        re.search(
            r"\b(global(?:ly)?|worldwide|all regions)\b",
            headline if not location else location,
            re.I,
        )
    )
    if world:
        return {"global"}, True
    if not codes:
        for zone, pat in LOCATIONS.items():
            if re.search(r"\b(?:" + pat + r")\b", text, re.I) or (
                zone == "EE.UU." and re.search(r"\bUS\b", text)
            ):
                areas.add(zone)
    named = set(
        re.findall(
            r"\b(?:(?:north |south |west )?central us|east us(?: 2)?|west us(?: [23])?|north europe|west europe|uk south|uk west|france central|germany west central|sweden central|switzerland north|paris|frankfurt|london|dublin|amsterdam|new york|chicago|ashburn|los angeles)\b",
            text.lower(),
        )
    )
    outside = bool(codes or re.search(r"\b(?:" + OUTSIDE + r")\b", text, re.I))
    if not areas and not outside:
        if location:
            return region_scope("", headline)
        return None, False
    several = (
        len(named) > 1
        or len(areas) > 1
        or bool(
            re.search(
                r"\b(multiple regions|multi[- ]region(?:al)?|several regions|across (?:Europe|the US))\b",
                headline,
                re.I,
            )
        )
    )
    return areas, several


def timestamp(value):
    if isinstance(value, (int, float)) or str(value).isdigit():
        return int(value)
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not t.tzinfo:
        raise ValueError("fecha sin zona")
    return int(t.timestamp())


def notices(name):
    link = CLOUD[name]
    if name == "Cloudflare":
        data = json.loads(get(link + "api/v2/incidents/unresolved.json"))["incidents"]
        if not isinstance(data, list):
            raise ValueError("formato Cloudflare")
        for i in data:
            if i.get("resolved_at") or i.get("status") in ("resolved", "postmortem"):
                continue
            power = {"none": 0, "minor": 0, "major": 1, "critical": 2}[i["impact"]]
            if not power and not i.get("id"):
                continue
            places = " ".join(c["name"] for c in i.get("components", []))
            title = i["name"]
            if region_scope(places, "")[0] is None:
                places = ""
            yield i["id"], timestamp(i["created_at"]), power, places, title
    elif name == "AWS":
        data = json.loads(get("https://health.aws.amazon.com/public/currentevents"))
        if not isinstance(data, list):
            raise ValueError("formato AWS")
        for i in data:
            title = i["summary"]
            if str(i.get("status")).lower() in (
                "resolved",
                "closed",
                "minor",
                "informational",
            ) or re.match("resolved", title, re.I):
                continue
            place = " ".join(
                str(i.get(k) or "") for k in ("region_name", "service", "arn")
            )
            if region_scope(place, "")[0] is None:
                place = ""
            power = (
                2
                if str(i.get("status")) in ("3", "critical")
                or re.search(
                    "unavailable|disruption|outage|region availability", title, re.I
                )
                else 1
            )
            yield i.get("arn") or str(i.get("service")) + str(i["date"]), timestamp(
                i["date"]
            ), power, place, title
    elif name == "Google Cloud":
        data = json.loads(get(link + "incidents.json"))
        if not isinstance(data, list) or not data:
            raise ValueError("formato Google")
        for i in data:
            latest = i.get("most_recent_update") or {}
            status = latest.get("status") or i.get("status")
            if i.get("end") or status in ("RESOLVED", "AVAILABLE"):
                continue
            if not i.get("begin"):
                raise ValueError("aviso Google sin fecha")
            power = (
                2
                if status == "SERVICE_OUTAGE"
                else int(
                    i.get("severity") in ("high", "medium")
                    or status == "SERVICE_DISRUPTION"
                )
            )
            if not power and not i.get("id"):
                continue
            places = (
                latest.get("affected_locations")
                or i.get("currently_affected_locations")
                or i.get("affected_locations")
                or []
            )
            place = " ".join(
                (
                    str(p.get("id") or p.get("title") or "")
                    if isinstance(p, dict)
                    else str(p)
                )
                for p in places
            )
            yield i["id"], timestamp(i["begin"]), power, place, i.get(
                "external_desc"
            ) or i.get("description", "")
    else:
        root = ET.fromstring(get(link + "feed/"))
        if root.findtext("./channel/title") != "Azure Status":
            raise ValueError("formato Azure")
        for i in root.findall("./channel/item"):
            title = i.findtext("title") or ""
            if re.match(
                r"\s*\[?(resolved|mitigated|post incident|post-incident|pir\b|maintenance)",
                title,
                re.I,
            ):
                continue
            start = int(
                email.utils.parsedate_to_datetime(i.findtext("pubDate")).timestamp()
            )
            power = (
                2
                if re.search(
                    r"outage|unavailab|critical|service interruption", title, re.I
                )
                else 1
            )
            desc = re.sub(r"<[^>]*>", " ", i.findtext("description") or "")
            where = title if region_scope("", title)[0] is not None else desc[:450]
            yield i.findtext("guid") or title, start, power, where, title


def cloud(name, now, previous=None):
    previous = previous or {}
    seen = {}
    active = []
    unknown = False
    for identity, start, power, places, title in notices(name):
        if not identity or start <= 0 or start > now + 300:
            raise ValueError("aviso inválido")
        areas, multi = region_scope(places, title)
        if areas is None:
            unknown = unknown or bool(power)
            areas = set()
        old = previous.get(identity)
        since = old["since"] if old else start
        if old and (
            power > old["power"]
            or areas - set(old["areas"])
            or (multi and not old["multi"])
        ):
            since = now
        seen[identity] = dict(
            power=power, areas=sorted(areas), multi=multi, since=since
        )
        if not areas or not power:
            continue
        if now - since >= 86400 and not (multi and power == 2):
            continue
        active.append((power, multi, areas))
    level = (
        3
        if any(p == 2 and m for p, m, _ in active)
        else 2 if active else 0 if unknown else 1
    )
    if active:
        zones = set().union(*(a for _, _, a in active))
        region = (
            "global"
            if "global" in zones
            else " y ".join(
                sorted(
                    {
                        (
                            "EE.UU."
                            if a.startswith("us-")
                            else "Europa" if a.startswith(("eu-", "europe-")) else a
                        )
                        for a in zones
                    }
                )
            )
        )
        detail = f"{len(active)} avisos relevantes · {region}"
    else:
        detail = (
            "sin datos de ubicación"
            if unknown
            else "0 avisos relevantes en EE.UU. y Europa"
        )
    return Reading(
        "Nube",
        name,
        level,
        detail,
        (CLOUD[name],),
        cloud_state=seen,
        critical=any(p == 2 for p, _, _ in active),
    )


def correlate_cloud(rows):
    affected = [r for r in rows if r.sector == "Nube" and r.level >= 2]
    if len({r.label for r in affected}) >= 2:
        level = 5 if len({r.label for r in affected if r.critical}) >= 3 else 4
        for r in affected:
            r.level = level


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


def sources(prior=None):
    prior = prior or {}
    yield "Aviación", "Jets", jets
    for group, labels, fn in [
        ("Nube", CLOUD, lambda name, now: cloud(name, now, prior.get(name))),
        ("Electricidad", GRID, demand),
        ("Internet", EU, network),
        ("Aviación", AIR, flight),
    ]:
        for key in labels:
            yield group, EU.get(key, key), lambda now, k=key, f=fn: f(k, now)
