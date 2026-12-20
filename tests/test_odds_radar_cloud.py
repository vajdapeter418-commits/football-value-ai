"""Optional local PostgreSQL integration test. Never contacts an odds provider."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from importlib.util import find_spec
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from odds_radar import core
from odds_radar.watch import WatchManager
from test_odds_radar import BOOKS, T, event


class ArchiveTests(unittest.TestCase):
    def test_midnight_and_reschedule(self):
        with tempfile.TemporaryDirectory() as folder:
            store = core.Store(Path(folder) / "legacy.sqlite")
            start = T.replace(hour=23)
            store.capture(event(start), start - timedelta(minutes=30), BOOKS)
            store.add_event(event(start + timedelta(days=1)), T)
            self.assertEqual(len(store.archive("2026-12-19")), 7)
            self.assertFalse(store.archive("2026-12-18"))


@unittest.skipUnless(find_spec("pgserver"), "install pgserver for local PostgreSQL")
class CloudTests(unittest.TestCase):
    @patch("odds_radar.core.urlopen", side_effect=AssertionError("network forbidden"))
    def test_import_resume_and_concurrent_claim(self, network):
        import pgserver
        from odds_radar.cloud import CloudStore
        folder = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(folder) / "legacy.sqlite"
        old = core.Store(path)
        item = event(T + timedelta(minutes=50))
        old.capture(item, T, BOOKS)
        old.reserve("test", 3, 36, T)
        old.attempt("pilot:e1", T)
        token = WatchManager(old).state.start("e1", 900, T)
        server = pgserver.get_server(Path(folder) / "pg")
        self.addCleanup(server.cleanup)
        stores = [CloudStore(server.get_uri(), path) for _ in range(2)]
        for store in stores:
            self.addCleanup(store.pool.close)
            self.assertEqual(store.used("2026-12-18"), 3)
            self.assertEqual(len(store.archive("2026-12-18")), 7)
            self.assertEqual(WatchManager(store).state.get()["token"], token)
            self.assertIsNone(store.reserve("overflow", 34, 36, T))
        managers = [WatchManager(store) for store in stores]
        apis = [core.API("fake", store, BOOKS, 36) for store in stores]
        with patch.object(core.API, "request", return_value=item) as request:
            self.assertEqual(managers[0].tick(apis[0], lambda: T), "wait")
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda i: managers[i].tick(
                    apis[i], lambda: T + timedelta(minutes=15)), range(2)))
            self.assertCountEqual(results, ["ok", "wait"])
            request.assert_called_once()
        self.assertEqual(len(stores[1].dashboard("2026-12-18")["events"][0]["series"]), 7)
        network.assert_not_called()


class CloudTlsTests(unittest.TestCase):
    @patch("odds_radar.cloud.ConnectionPool")
    def test_explicit_ca_and_hostname_verification(self, pool):
        import certifi
        import ssl
        from odds_radar.cloud import CloudStore, RadarConnection

        CloudStore("postgresql://example.invalid/db?sslmode=disable", "unused")
        options = pool.call_args.kwargs
        self.assertIs(options["connection_class"], RadarConnection)
        params = options["kwargs"]
        self.assertEqual(params["sslmode"], "verify-full")
        self.assertEqual(params["sslrootcert"], certifi.where())
        self.assertTrue(ssl.create_default_context(cafile=params["sslrootcert"]).get_ca_certs())

    def test_pool_logs_only_safe_diagnostic(self):
        from psycopg import Connection, OperationalError
        from psycopg_pool import ConnectionPool, PoolTimeout
        from odds_radar.cloud import RadarConnection

        error = OperationalError("postgresql://owner:secret@private/db SSL error: certificate verify failed")
        with patch.object(Connection, "connect", side_effect=error):
            with self.assertLogs("psycopg.pool", level="WARNING") as logs:
                with ConnectionPool(connection_class=RadarConnection, min_size=0, max_size=1) as pool:
                    with self.assertRaises(PoolTimeout):
                        pool.getconn(timeout=0.5)
        output = " ".join(logs.output)
        self.assertIn("certificate verification failed", output)
        self.assertIn("CA=certifi", output)
        self.assertNotIn("secret", output)
        self.assertNotIn("private", output)
