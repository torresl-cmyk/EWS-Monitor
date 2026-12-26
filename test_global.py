import unittest
import datetime as dt
from unittest.mock import Mock, patch
import global_sources as gs
import ews_global as g
from global_sources import Reading as R

NOW = 1798296000
NET = R(
    "Internet", "Francia", 3, "-27%", ("https://radar.cloudflare.com/fr/outage-center",)
)
ELEC = R("Electricidad", "Francia", 3, "-24%")
OK = R("Internet", "Francia", 1, "ok")
GAP = R("Internet", "Francia", 0, "sin datos")


class Global(unittest.TestCase):
    def test_aws_compressed(self):
        import gzip
        import email.utils
        from unittest.mock import MagicMock

        response = MagicMock()
        response.headers = {"Date": email.utils.formatdate(usegmt=True)}
        response.read.return_value = gzip.compress("[]".encode("utf-16"))
        with patch("urllib.request.urlopen") as request:
            request.return_value.__enter__.return_value = response
            self.assertEqual(gs.cloud("AWS", NOW).level, 1)

    def test_scope(self):
        checks = list(gs.sources())
        self.assertEqual(len(checks), 24)
        self.assertEqual(len({(a, b) for a, b, _ in checks}), 24)
        self.assertEqual(len(gs.EU), 9)
        self.assertEqual(
            {a for a, _, _ in checks}, {"Nube", "Internet", "Aviación", "Electricidad"}
        )

    def test_alert(self):
        state = {}
        send = Mock(return_value=True)
        for delta, rows, n in [(0, [NET], 1), (900, [NET], 1), (1800, [NET, ELEC], 2)]:
            g.analyze(rows, state, NOW + delta, False, send)
            self.assertEqual(send.call_count, n)
        text = send.call_args.args[0]
        self.assertIn("NIVEL 4", text)
        self.assertIn("30 min", text)
        self.assertIn("https://radar.cloudflare.com", text)
        self.assertIn("no confirma", text)
        self.assertEqual(g.severity([NET, ELEC, R("Nube", "AWS", 3, "aviso")]), 5)
        self.assertEqual(g.severity([NET, NET]), 3)

    def test_missing_is_not_recovery(self):
        state = {}
        send = Mock(return_value=True)
        for n, r in enumerate([NET, GAP, GAP, GAP, GAP]):
            g.analyze([r], state, NOW + n * 900, False, send)
        self.assertEqual(send.call_count, 2)
        self.assertIn("Sin datos", send.call_args.args[0])
        self.assertTrue(state["active"])
        delivered, _ = g.analyze([OK], state, NOW + 4500, False, send)
        self.assertEqual(delivered, ["cierre", "recuperación"])

    def test_delivery(self):
        state = {}
        send = Mock(side_effect=[False, True, True])
        self.assertEqual(g.analyze([NET], state, NOW, False, send)[1], ["alerta"])
        self.assertNotIn("active", state)
        self.assertEqual(
            g.analyze([NET], state, NOW + 900, True, send)[0], ["alerta", "latido"]
        )

    def test_old_rss(self):
        with patch.object(
            gs,
            "get",
            return_value="<rss><channel><item><pubDate>Fri, 18 Dec 2026 18:29:30 GMT</pubDate></item></channel></rss>",
        ):
            self.assertEqual(gs.jets(NOW).level, 1)
            jet = gs.jets(1797618600)
            self.assertEqual(jet.level, 3)
            s = {}
            self.assertEqual(
                g.analyze([jet], s, NOW, False, lambda x: True)[0], ["alerta"]
            )
            self.assertFalse(g.analyze([jet], s, NOW + 900, False, lambda x: True)[0])

    def test_load(self):
        with patch.object(
            gs, "power_rows", return_value=[(NOW - 900, 72, 100), (NOW, 75, 100)]
        ):
            self.assertEqual(gs.demand("Francia", NOW).level, 3)
            with self.assertRaises(ValueError):
                gs.demand("Francia", NOW + 6000)

    def test_cloud(self):
        for name, body, expected in [
            ("AWS", "[]", 1),
            (
                "AWS",
                '[{"date":1772369485,"summary":"Disruption","service":"s3-me-south-1"}]',
                1,
            ),
            (
                "AWS",
                '[{"date":1798295900,"summary":"Disruption","service":"s3-us-east-1"}]',
                2,
            ),
            (
                "Google Cloud",
                '[{"begin":"2026-12-26T10:00:00Z","id":"G","status":"SERVICE_OUTAGE","affected_locations":[{"id":"us-west1"},{"id":"europe-west1"}]}]',
                3,
            ),
            ("Azure", "<rss><channel><title>Azure Status</title></channel></rss>", 1),
            ("Cloudflare", '{"incidents":[{"impact":"minor"}]}', 1),
        ]:
            with patch.object(gs, "get", return_value=body):
                self.assertEqual(gs.cloud(name, NOW).level, expected)

    def test_duplicate(self):
        with patch.object(g, "collect") as fetch, patch.object(
            g.Path, "exists", return_value=True
        ), patch.object(
            g.Path, "read_text", return_value='{"last_poll":1798295990}'
        ), patch.object(
            g.time, "time", return_value=NOW
        ):
            self.assertEqual(g.main(), 0)
            fetch.assert_not_called()


class ReportTests(unittest.TestCase):
    def test_ranking(self):
        watch = R("Aviación", "ATL", 2, "salidas 8% · llegadas 3%")
        with patch.object(g, "history", return_value=({"Aviación ATL": 6}, {})):
            body = g.report(
                [OK, watch, R("Nube", "AWS", 0, "sin datos")], NOW, {}, "PRUEBA", 0
            )
        self.assertIn("NIVEL 2/5", body)
        self.assertIn("1. Aviación", body)
        self.assertIn("máxima tasa de cancelaciones de hoy 8%", body)
        self.assertNotIn("↑2", body)
        self.assertIn("2/3 (67%)", body)
        self.assertIn("Sin datos · Nube AWS", body)
        self.assertEqual(g.severity([watch, NET]), 3)
        self.assertEqual(g.severity([GAP]), 0)
        self.assertEqual(g.severity([OK]), 1)
        self.assertEqual(g.severity([watch, OK]), 2)

    def test_one_aviation_value(self):
        rows = [
            R("Aviación", "JFK", 1, "salidas 2% · llegadas 1%"),
            R("Aviación", "ATL", 3, "salidas 1% · llegadas 26%"),
        ]
        body = g.report(rows, NOW, {}, "PRUEBA")
        self.assertIn("máxima tasa de cancelaciones de hoy 26%", body)
        self.assertIn("Alerta >25% · Grave >40% · Extremo >50%", body)
        for word in ("Atlanta", "JFK", "salidas", "llegadas", "mundial", "↑", "↓", "→"):
            self.assertNotIn(word, body)
        self.assertNotIn("Mundo", gs.AIR)
        gap = R("Aviación", "ATL", 0, "sin datos")
        body = g.report([gap], NOW, {}, "PRUEBA")
        self.assertNotIn("tasa de cancelaciones", body)
        self.assertIn("sin datos", body)

    def test_small_gap_quiet(self):
        state = {}
        send = Mock()
        for i in range(4):
            g.analyze(
                [GAP] + [R("Internet", str(n), 1, "ok") for n in range(7)],
                state,
                NOW + i * 900,
                False,
                send,
            )
        send.assert_not_called()

    def test_preview_once(self):
        with patch.object(g.bot, "HEARTBEAT", True), patch.object(
            g.bot, "DRY_RUN", False
        ), patch.object(g, "collect", return_value=[NET]), patch.object(
            g.bot, "send_telegram", return_value=True
        ) as send, patch.object(
            g.Path, "write_text"
        ) as write:
            with patch("builtins.print"):
                self.assertEqual(g.main(), 0)
            send.assert_called_once()
            self.assertIn("PRUEBA", send.call_args.args[0])
            write.assert_not_called()


class AviationRates(unittest.TestCase):
    def test_strict_cutoffs(self):
        for p, level in [
            (0, 1),
            (4.99, 1),
            (5, 2),
            (25, 2),
            (25.01, 3),
            (40, 3),
            (40.01, 4),
            (50, 4),
            (50.01, 5),
            (100, 5),
        ]:
            self.assertEqual(gs.flight_level(p), level)
        for p in (-1, 101):
            with self.assertRaises(ValueError):
                gs.flight_level(p)

    def test_airport_rate(self):
        def row(direction, rate):
            return f'<table id="{direction}-cancel-table"><th>Cancelled</th><tr><td>19</td><td>{rate}%</td><td>82</td><td>99%</td><td><a href="/live/airport/KATL/cancelled_{direction}">ATL</a></td></tr></table>'

        with patch.object(
            gs, "get", side_effect=[row("origin", 1), row("destination", 41)]
        ):
            r = gs.flight("ATL", NOW)
        self.assertEqual(r.level, 4)
        self.assertEqual(g.severity([r, OK]), 4)
        self.assertEqual(g.metric(r), 41)
        with self.assertRaises(ValueError):
            gs.airport_rate(row("origin", 12), "KORD", "origin")
        with self.assertRaises(ValueError):
            gs.airport_rate(row("origin", 101), "KATL", "origin")
        with self.assertRaises(ValueError):
            g.metric(R("Aviación", "ATL", 2, "49 cancelaciones hoy (umbral 50)"))

    def test_escalation(self):
        state = {}
        send = Mock(return_value=True)
        for n, pct in enumerate([25, 26, 40, 41, 50, 51]):
            r = R(
                "Aviación", "ATL", gs.flight_level(pct), f"salidas {pct}% · llegadas 0%"
            )
            g.analyze([r], state, NOW + n * 100, False, send)
        self.assertEqual(
            [c.args[0].splitlines()[0] for c in send.call_args_list],
            ["🟠 NIVEL 3/5 · ALERTA", "🔴 NIVEL 4/5 · GRAVE", "🟣 NIVEL 5/5 · EXTREMO"],
        )


class Digital(unittest.TestCase):
    def event(self, zone, impact=1, age=100, prior=None, name="AWS", title="Incident"):
        with patch.object(
            gs, "notices", return_value=[("i", NOW - age, impact, zone, title)]
        ):
            return gs.cloud(name, NOW, prior)

    def test_target(self):
        for region in (
            "me-central-1",
            "me-south-1",
            "ap-south-1",
            "Bahrain",
            "Canada",
            "sa-east-1",
        ):
            self.assertEqual(self.event(region, 2).level, 1)
        for region in (
            "us-east-1",
            "us-west2",
            "europe-west1",
            "eu-west-2",
            "West Europe",
            "East US",
            "London",
            "US",
            "United States",
        ):
            self.assertEqual(self.event(region).level, 2)
        self.assertEqual(self.event("", title="Please contact us").level, 0)
        self.assertEqual(self.event("us-west-1", 0).level, 1)
        self.assertEqual(self.event("eu-west-1", age=86400).level, 1)

    def test_change(self):
        old = self.event("eu-west-2", age=90000)
        self.assertEqual(old.level, 1)
        unchanged = self.event(
            "eu-west-2", age=90100, prior=old.cloud_state, title="Update"
        )
        self.assertEqual(unchanged.level, 1)
        self.assertEqual(self.event("eu-west-2", 2, 90100, old.cloud_state).level, 2)
        self.assertEqual(
            self.event("eu-west-2 us-west-1", 1, 90100, old.cloud_state).level, 2
        )
        self.assertEqual(
            self.event("eu-west-2 us-west-1", 2, 90100, old.cloud_state).level, 3
        )
        self.assertEqual(self.event("global", 2, 91000).level, 3)

    def test_simultaneous(self):
        for count, critical, expected in [(1, 1, 2), (2, 0, 4), (3, 2, 4), (3, 3, 5)]:
            rows = [
                self.event("us-east-1", 2 if n < critical else 1, name=name)
                for n, name in enumerate(list(gs.CLOUD)[:count])
            ]
            gs.correlate_cloud(rows)
            self.assertEqual(g.severity(rows), expected)
        a = self.event("London")
        gs.correlate_cloud([a, a])
        self.assertEqual(a.level, 2)

    def test_azure(self):
        raw = "<rss><channel><title>Azure Status</title><item><title>Service outage - East US and West US</title><pubDate>Sat, 26 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>"
        with patch.object(gs, "get", return_value=raw):
            self.assertEqual(gs.cloud("Azure", NOW).level, 3)

    def test_minor_becomes_major(self):
        data = {
            "incidents": [
                {
                    "id": "abcd",
                    "created_at": NOW - 90000,
                    "name": "London",
                    "impact": "minor",
                }
            ]
        }
        with patch.object(gs, "get", side_effect=lambda _: gs.json.dumps(data)):
            previous = gs.cloud("Cloudflare", NOW)
            self.assertEqual(previous.level, 1)
            data["incidents"][0]["impact"] = "major"
            self.assertEqual(gs.cloud("Cloudflare", NOW, previous.cloud_state).level, 2)
