"""The Weather Underground forecast in high_temp_trading.py is read by date, not
by index (Jack 2026-12-22: "Yes on both").

WU's 5-day list still starts with yesterday, its high null, for some hours
after local midnight. The 04:02 CT run is 02:02-03:02 in the Pacific and
Mountain cities, so index 0 was that null there and those seven cities traded
on the NWS forecast alone. high_temp_trading.py talks to Kalshi on import, so
-- like test_high_temp_sizing.py -- this lifts the function out of the source
and runs it on a canned response. No network.

    python -m unittest test_high_temp_wu
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import os
import types
import unittest

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "high_temp_trading.py")
DAYS = ["2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27"]


def src():
    with open(SRC, encoding="utf-8") as f:
        return f.read()


def valid(days, offset="-0800"):
    return [f"{d}T07:00:00{offset}" for d in days]


class Resp:
    def __init__(self, body, status=200):
        self.body, self.status_code, self.text = body, status, str(body)

    def json(self):
        return self.body


def read(responses, day, city="Los Angeles"):
    """(the value, the alerts, the number of requests) for these responses."""
    s = src()
    start = s.index("def get_weatherunderground_forecast(city, coords, target_date):")
    end = s.index('    return "N/A"\n', start) + len('    return "N/A"\n')
    alerts, left, sent = [], list(responses), []

    def get(url, timeout=None):
        sent.append(url)
        return left.pop(0)

    exc = types.SimpleNamespace(Timeout=type("Timeout", (Exception,), {}),
                                RequestException=type("RequestException", (Exception,), {}))
    g = {"requests": types.SimpleNamespace(get=get, exceptions=exc), "time": types.SimpleNamespace(sleep=lambda s: None),
         "alert": lambda kind, msg, extra=None: alerts.append((kind, msg, extra)), "print": lambda *a, **k: None}
    exec(s[start:end], g)
    return g["get_weatherunderground_forecast"](city, (33.94, -118.41), day), alerts, len(sent)


class TestWuByDate(unittest.TestCase):

    def test_yesterday_still_first_reads_today(self):
        # 02:02 in Los Angeles on 12/23: the list starts on 12/22, its high null
        r = Resp({"temperatureMax": [None, 66, 67, 68, 65, 64], "validTimeLocal": valid(DAYS)})
        self.assertEqual(read([r], "2026-12-23"), (66, [], 1))

    def test_a_list_that_rolled_reads_its_first_entry(self):
        r = Resp({"temperatureMax": [66, 67, 68, 65, 64], "validTimeLocal": valid(DAYS[1:])})
        self.assertEqual(read([r], "2026-12-23"), (66, [], 1))

    def test_an_evening_run_reads_tomorrow(self):
        # the evening of 12/22: today's high is already null, tomorrow is index 1
        r = Resp({"temperatureMax": [None, 66, 67], "validTimeLocal": valid(DAYS[:3])})
        self.assertEqual(read([r], "2026-12-23")[0], 66)
        # and past midnight in the East, where the list has rolled
        r = Resp({"temperatureMax": [40, 41], "validTimeLocal": valid(DAYS[1:3], "-0500")})
        self.assertEqual(read([r], "2026-12-23")[0], 40)

    def test_never_another_days_high(self):
        for body, err in (
                ({"temperatureMax": [70, 71], "validTimeLocal": valid(DAYS[2:4])}, "target date 2026-12-23 not in"),
                ({"temperatureMax": [70, None], "validTimeLocal": valid(DAYS[:2])}, "temperatureMax[1] is null"),
                ({"temperatureMax": [70], "validTimeLocal": valid(DAYS[:2])}, "temperatureMax[1] is null"),
                ({"temperatureMax": [70, 71], "validTimeLocal": [None, None]}, "target date 2026-12-23 not in"),
                ({"temperatureMax": [70, 71]}, "validTimeLocal missing"),
                ({"errors": []}, "missing from response")):
            got, alerts, sent = read([Resp(body)], "2026-12-23")
            self.assertEqual((got, sent), ("N/A", 1), body)     # a wrong shape is not retried
            self.assertEqual([a[0] for a in alerts], ["FORECAST_FAILED"])
            self.assertIn(err, alerts[0][1])

    def test_a_busy_server_is_still_retried(self):
        ok = Resp({"temperatureMax": [None, 66], "validTimeLocal": valid(DAYS[:2])})
        self.assertEqual(read([Resp("busy", 503), ok], "2026-12-23"), (66, [], 2))

    def test_the_run_asks_for_the_day_it_trades(self):
        s = src()
        loop = s[s.index("for city, coords in cities.items():\n    # the market day this run trades"):]
        loop = loop[:loop.index("forecast_table = pd.DataFrame(forecast_data)")]
        self.assertIn("timedelta(days=variable)).strftime('%Y-%m-%d')", loop)
        self.assertIn("get_weatherunderground_forecast(city, coords, _market_day)", loop)
        self.assertIn('"Forecast Date": _market_day,', loop)


if __name__ == "__main__":
    unittest.main()
