import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import desk


class InvestmentDeskTest(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        data = Path(workspace.name)
        location = patch.multiple(desk, DATA_HOME=data, DB_PATH=data / "state/investment.sqlite3")
        location.start()
        self.addCleanup(location.stop)
        desk.initialize()
        self.db = desk.connect(write=True)
        self.addCleanup(self.db.close)
        self.time = desk.now()

    def test_observation_does_not_consume_recommendation(self):
        seen = desk.iso(self.time - timedelta(minutes=20))
        bar_time = desk.iso(self.time - timedelta(minutes=5))
        evidence = {"id": "test:1", "kind": "news", "url": "https://example.com/test", "source": "test",
                    "published_at": seen, "time_basis": "fixture", "body": "fixture event"}
        self.assertEqual(desk.put(self.db, evidence, seen), 1)
        self.assertEqual(desk.put(self.db, evidence, desk.iso(self.time)), 0)
        plan = {"evidence_id": evidence["id"], "market": "crypto_futures", "symbol": "ETHUSDT",
                "side": "short", "entry": [2390, 2400], "trigger": 2400, "stop": 2450,
                "targets": [2350, 2250], "expires_at": desk.iso(self.time + timedelta(hours=1)),
                "thesis": "sample", "invalidation": "sample"}
        quote = {"status": "fresh", "price": 2395, "previous_close": 2410, "close": 2395, "bar_time": bar_time}
        settings = desk.profile()
        settings["risk_per_trade"]["USDT"] = None
        with patch.object(desk, "crypto_market", return_value=quote), patch.object(desk, "profile", return_value=settings):
            self.assertEqual(desk.claim(self.db, plan)["status"], "触发观察")
            settings["risk_per_trade"]["USDT"] = 100
            settings["max_position_notional"]["USDT"] = 2000
            settings["approved_directions"]["crypto_futures"] = ["short"]
            quote["bar_time"] = desk.iso(self.time - timedelta(minutes=25))
            self.assertEqual(desk.claim(self.db, plan)["status"], "观察")
            quote["bar_time"] = bar_time
            self.assertEqual(desk.claim(self.db, plan)["status"], "下单建议")
            self.assertEqual(desk.claim(self.db, plan)["status"], "重复")

    def test_x_error_preserves_cursor(self):
        stamp = desk.iso(self.time)
        pages = [
            {"meta": {"next_token": "next"}, "data": [{"id": "12", "created_at": stamp, "text": "new"}]},
            {"meta": {}, "data": [{"id": "11", "created_at": stamp, "note_post": {"text": "extended"},
                                   "referenced_posts": [{"type": "quoted", "id": "7"}]}]},
        ]
        with patch.dict(os.environ, {"X_BEARER_TOKEN": "fixture-token"}):
            with patch.object(desk, "get_json", side_effect=pages) as endpoint:
                self.assertEqual(desk.sync_x(self.db)["cursor"], "12")
                query = endpoint.call_args_list[0].args[1]
                self.assertEqual(query["post.fields"], "created_at,note_post")
                self.assertNotIn("exclude", query)
            self.assertEqual(desk.latest(self.db, "x:11")["body"], "extended")
            self.assertIn("https://x.com/i/status/7", desk.latest(self.db, "x:11")["title"])
            invalid = {"meta": {}, "errors": [{"message": "partial page"}], "data": [{"id": "13"}]}
            with patch.object(desk, "get_json", return_value=invalid):
                with self.assertRaises(ValueError):
                    desk.sync_x(self.db)
            self.assertEqual(desk.state(self.db, "x_cursor"), "12")
            self.assertIsNone(desk.latest(self.db, "x:13"))

    def test_local_credentials_preserve_literal_value_and_shell_precedence(self):
        (desk.DATA_HOME / ".env").write_text(
            "# fixtures\nX_BEARER_TOKEN=some=value\nALPACA_ACCOUNT=paper\nUNRELATED=ignored\n", encoding="utf-8")
        with patch.dict(os.environ, {"ALPACA_ACCOUNT": "live"}, clear=True):
            credentials = desk.data_credentials()
        self.assertEqual(credentials["X_BEARER_TOKEN"], "some=value")
        self.assertEqual(credentials["ALPACA_ACCOUNT"], "live")
        self.assertNotIn("UNRELATED", credentials)

    def test_initialize_preserves_existing_private_state(self):
        profile = desk.DATA_HOME / "profile.json"
        profile.write_text('{"confirmed_interests": ["fixture"]}', encoding="utf-8")
        dotenv = desk.DATA_HOME / ".env"
        dotenv.write_text("ALPACA_ACCOUNT=live\n", encoding="utf-8")
        with self.db:
            desk.state(self.db, "x_cursor", "12")
        self.assertEqual(desk.initialize()["database"], "ok")
        self.assertEqual(desk.profile()["confirmed_interests"], ["fixture"])
        self.assertEqual(dotenv.read_text(encoding="utf-8"), "ALPACA_ACCOUNT=live\n")
        self.assertEqual(desk.state(self.db, "x_cursor"), "12")


if __name__ == "__main__":
    unittest.main()
