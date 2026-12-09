"""
Tests for the shared HTTP client: how far apart requests start, the
User-Agent, and how it backs off on 429 / 503 (Retry-After, retries, giving
up, cancelling).

No network and no real waiting: a fake session answers from a script and a
fake clock stands in for the time module.

Run from the repo root with:

    python -m unittest tests.test_http_client
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest import mock

from _version import VERSION
from core import http_client
from core.http_client import (
    Cancelled, HttpClient, RateLimitedError, parse_http_date, retry_after_seconds,
)


class _Clock:
    """Stands in for the time module: sleeping only moves the clock forward."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.slept = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept += seconds
        self.now += seconds


class _Response:
    def __init__(self, status_code: int, headers: dict | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}

    @property
    def ok(self) -> bool:
        return self.status_code < 400


class _Session:
    """Answers each request with the next scripted response; records when each started."""

    def __init__(self, responses: list[_Response], clock: _Clock) -> None:
        self._responses = list(responses)
        self._clock = clock
        self.headers: dict[str, str] = {}
        self.starts: list[float] = []

    def request(self, method: str, url: str, **kwargs) -> _Response:
        self.starts.append(self._clock.now)
        return self._responses.pop(0)

    def close(self) -> None:
        pass


class _ClientTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = _Clock()
        for patcher in (mock.patch.object(http_client, "time", self.clock),
                        mock.patch.object(http_client, "_last_start", float("-inf"))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.waits: list[tuple[float, int]] = []

    def client(self, *responses: _Response) -> HttpClient:
        self.session = _Session(list(responses), self.clock)
        return HttpClient(on_wait=lambda s, code: self.waits.append((s, code)),
                          session=self.session)


class TestPacing(_ClientTest):
    def test_requests_start_at_least_the_minimum_interval_apart(self) -> None:
        client = self.client(_Response(200), _Response(200), _Response(200))
        for _ in range(3):
            client.get("https://registry.npmjs.org/a")
        starts = self.session.starts
        for earlier, later in zip(starts, starts[1:]):
            self.assertGreaterEqual(later - earlier, http_client.MIN_INTERVAL - 1e-9)

    def test_no_wait_when_the_previous_request_was_long_ago(self) -> None:
        client = self.client(_Response(200), _Response(200))
        client.get("https://registry.npmjs.org/a")
        self.clock.now += 5
        client.get("https://registry.npmjs.org/b")
        self.assertEqual(self.clock.slept, 0)

    def test_requests_name_the_app(self) -> None:
        self.client()
        agent = self.session.headers["User-Agent"]
        self.assertTrue(agent.startswith(f"package-json-updater/{VERSION} "), agent)


class TestBackOff(_ClientTest):
    def test_waits_as_long_as_retry_after_asks_then_retries(self) -> None:
        client = self.client(_Response(429, {"Retry-After": "3"}), _Response(200))
        self.assertEqual(client.get("https://registry.npmjs.org/a").status_code, 200)
        self.assertEqual(self.waits, [(3.0, 429)])
        self.assertGreaterEqual(self.session.starts[1] - self.session.starts[0], 3)

    def test_understands_a_retry_after_date(self) -> None:
        when = datetime.now(timezone.utc) + timedelta(seconds=30)
        client = self.client(
            _Response(429, {"Retry-After": format_datetime(when, usegmt=True)}),
            _Response(200))
        client.get("https://registry.npmjs.org/a")
        (wait, _code), = self.waits
        self.assertAlmostEqual(wait, 30, delta=2)

    def test_backs_off_without_retry_after(self) -> None:
        client = self.client(_Response(503), _Response(503), _Response(200))
        self.assertEqual(client.get("https://registry.npmjs.org/a").status_code, 200)
        self.assertEqual(self.waits, [(http_client.DEFAULT_RETRY_WAIT, 503),
                                      (2 * http_client.DEFAULT_RETRY_WAIT, 503)])

    def test_gives_up_when_the_server_keeps_refusing(self) -> None:
        refusals = [_Response(429, {"Retry-After": "1"})] * (http_client.MAX_RETRIES + 1)
        client = self.client(*refusals)
        with self.assertRaises(RateLimitedError) as caught:
            client.get("https://registry.npmjs.org/a")
        self.assertEqual(caught.exception.status_code, 429)
        self.assertEqual(len(self.session.starts), http_client.MAX_RETRIES + 1)

    def test_a_long_retry_after_stops_at_once(self) -> None:
        client = self.client(_Response(429, {"Retry-After": "3600"}))
        with self.assertRaises(RateLimitedError) as caught:
            client.get("https://registry.npmjs.org/a")
        self.assertEqual(caught.exception.retry_after, 3600)
        self.assertEqual(len(self.session.starts), 1)
        self.assertEqual(self.waits, [])

    def test_cancel_while_waiting(self) -> None:
        stop: list[bool] = []
        self.session = _Session([_Response(429, {"Retry-After": "30"}), _Response(200)],
                                self.clock)
        client = HttpClient(should_stop=lambda: bool(stop),
                            on_wait=lambda s, code: stop.append(True),  # cancel mid-wait
                            session=self.session)
        with self.assertRaises(Cancelled):
            client.get("https://registry.npmjs.org/a")
        self.assertEqual(len(self.session.starts), 1)
        self.assertLess(self.clock.slept, 30)

    def test_other_statuses_are_returned_as_they_are(self) -> None:
        client = self.client(_Response(404), _Response(500))
        self.assertEqual(client.get("https://registry.npmjs.org/a").status_code, 404)
        self.assertEqual(client.get("https://registry.npmjs.org/b").status_code, 500)
        self.assertEqual(self.waits, [])


class TestHeaderParsing(unittest.TestCase):
    def test_retry_after_seconds(self) -> None:
        self.assertEqual(retry_after_seconds("120"), 120.0)
        self.assertEqual(retry_after_seconds(" 5 "), 5.0)
        self.assertIsNone(retry_after_seconds(None))
        self.assertIsNone(retry_after_seconds("soon"))

    def test_retry_after_in_the_past_means_now(self) -> None:
        past = datetime.now(timezone.utc) - timedelta(hours=1)
        self.assertEqual(retry_after_seconds(format_datetime(past, usegmt=True)), 0.0)

    def test_http_date(self) -> None:
        self.assertEqual(parse_http_date("Tue, 03 Nov 2026 03:40:51 GMT"),
                         datetime(2026, 11, 3, 3, 40, 51, tzinfo=timezone.utc))
        self.assertIsNone(parse_http_date("yesterday"))
        self.assertIsNone(parse_http_date(None))


if __name__ == "__main__":
    unittest.main()
