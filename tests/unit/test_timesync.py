import unittest
from email.utils import formatdate

from engine.timesync import ClockSync, _parse_http_date, measure_clock


class _FakeResp:
    def __init__(self, ts):
        self.headers = {"date": formatdate(ts, usegmt=True)}


class _FakeApiRequest:
    def __init__(self, timestamps):
        self._iter = iter(timestamps)
        self._last = timestamps[-1]

    async def head(self, url, timeout=5000):
        try:
            ts = next(self._iter)
            self._last = ts
        except StopIteration:
            ts = self._last
        return _FakeResp(ts)


class TestTimeSync(unittest.IsolatedAsyncioTestCase):
    def test_lead_ms_clamping(self):
        self.assertEqual(ClockSync(0.0, rtt_ms=80.0, min_rtt_ms=60.0, uncertainty_ms=20.0, edges=2).lead_ms, 40.0)
        self.assertEqual(ClockSync(0.0, rtt_ms=900.0, min_rtt_ms=800.0, uncertainty_ms=20.0, edges=2).lead_ms, 250.0)
        self.assertEqual(ClockSync(0.0, rtt_ms=-10.0, min_rtt_ms=0.0, uncertainty_ms=20.0, edges=2).lead_ms, 0.0)

    def test_parse_http_date(self):
        self.assertIsNone(_parse_http_date(""))
        self.assertIsNone(_parse_http_date("not-a-date"))
        ts = _parse_http_date("Sun, 06 Dec 2026 05:00:00 GMT")
        self.assertIsNotNone(ts)
        self.assertGreater(ts, 1700000000)

    async def test_measure_clock_edge_detection(self):
        import time
        base = int(time.time())
        # Warm-up, then 2 probes at base, then transition to base+1
        api = _FakeApiRequest([base, base, base, base + 1, base + 1])
        sync = await measure_clock(api, "https://example.com/", edges_target=1, fast=True)
        self.assertEqual(sync.source, "api-edge")
        self.assertEqual(sync.edges, 1)
        self.assertLess(abs(sync.offset), 2.5)


if __name__ == "__main__":
    unittest.main()
