import json
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
import ews_signals as s

NOW = 1798296000


class Signals(unittest.TestCase):
    def test_internet(self):
        series = dict(entityCode="AR", datasource="ping-slash24", step=600,
                      values=[100]*200+[100, 50, 50], **{"from": NOW-202*600})
        data = {"data": [[series]]}
        self.assertEqual(s.internet(data, "AR", NOW)[0], 50)
        series["values"][-1] = 100
        self.assertEqual(s.internet(data, "AR", NOW)[0], 0)
        series["values"][-2] = None
        with self.assertRaises(ValueError):
            s.internet(data, "AR", NOW)
        series["values"][-2] = 100
        with self.assertRaises(ValueError):
            s.internet(data, "AR", NOW+7200)

    def test_power(self):
        data = dict(fetched_at="2026-12-26T14:40:00Z", source_ts="2026-12-26 11:35 ART",
                    totales=dict(edenor=80000, edesur=70000))
        self.assertEqual(s.power(data, NOW)[0], 150000)
        with self.assertRaises(ValueError):
            s.power(data, NOW+1200)
        data["totales"]["edenor"] = None
        with self.assertRaises(ValueError):
            s.power(data, NOW)

    def test_flights(self):
        page = ('var cancelledQuery = {"timePeriod":"today","airportFilter":"SABE"};'
                '<h3>Total delays today at Aeroparque: 105</h3>'
                '<h3>Total cancellations today at Aeroparque:&nbsp;20</h3>')
        self.assertEqual(s.cancellations(page, "AEP")[0], 20)
        with self.assertRaises(ValueError):
            s.cancellations(page, "EZE")
        with self.assertRaises(ValueError):
            s.cancellations(page.replace("today", "yesterday"), "AEP")
        self.assertEqual(s.cancellations(page.replace("SABE","").replace(
            " at Aeroparque","").replace("20</","5,000</"),"Mundo")[0], 5000)

    def test_episodes(self):
        active = {}
        send = Mock(return_value=True)
        for n in (19,20,25,18,20,15,25):
            s.transition(active,"AEP",n,20,"test","url",send)
        self.assertEqual(send.call_count,2)

    def test_independent_monitors_and_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"state.json"
            path.write_text('{"last_rss_guid":"keep"}')
            tests = [("Internet AR",25,"url",Mock(side_effect=ValueError)),
                     ("Luz AMBA",150000,"url",lambda:(200000,"test"))]
            send = Mock(side_effect=[False,True])
            with patch("builtins.print"), patch.object(s, "sources", return_value=tests), patch.multiple(
                    s.ews, STATE_FILE=str(path), LOG_FILE=folder+"/log",
                    DRY_RUN=False, send_telegram=send):
                self.assertEqual(s.run(),1)
                self.assertNotIn("signals_active",json.loads(path.read_text()))
                s.run()
                s.run()
                state=json.loads(path.read_text())
                self.assertEqual(state["last_rss_guid"],"keep")
                self.assertIn("Luz AMBA",state["signals_active"])
                self.assertEqual(send.call_count,2)
                self.assertIn("SIN DATOS",Path(folder+"/log").read_text())
