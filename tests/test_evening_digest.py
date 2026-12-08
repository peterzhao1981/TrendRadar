import os
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime
from zoneinfo import ZoneInfo

with patch.dict(os.environ, {"LITELLM_LOCAL_MODEL_COST_MAP": "True"}):
    from trendradar.commands.evening_digest import deliver, due_dates
    from trendradar.__main__ import NewsAnalyzer
    from trendradar.core import load_config
    from trendradar.storage.base import NewsData, NewsItem, RSSData, RSSItem


class EveningDigestTests(unittest.TestCase):
    dates = ["2026-12-07", "2026-12-08"]

    def due(self, stamp):
        now = datetime.fromisoformat(stamp).replace(tzinfo=ZoneInfo("Asia/Shanghai"))
        return due_dates(self.dates, now)

    def test_evening_boundary_and_next_morning(self):
        self.assertEqual(self.due("2026-12-07T22:32"), [])
        self.assertEqual(self.due("2026-12-07T22:33"), self.dates[:1])
        self.assertEqual(self.due("2026-12-08T11:42"), self.dates[:1])
        self.assertEqual(self.due("2026-12-08T23:30"), self.dates)

    def test_delayed_delivery_uses_only_archived_day_and_retries_until_sent(self):
        now = datetime.fromisoformat("2026-12-08T11:42:00+08:00")
        config = load_config()
        config["SHOW_VERSION_UPDATE"] = False
        config["SCHEDULE"]["preset"] = "custom"
        config["AI_ANALYSIS"]["ENABLED"] = False
        config["AI_TRANSLATION"]["ENABLED"] = False
        config["TELEGRAM_BOT_TOKEN"] = config["TELEGRAM_CHAT_ID"] = "test"
        config["STORAGE"]["BACKEND"] = "local"
        with tempfile.TemporaryDirectory() as folder, patch(
            "trendradar.storage.manager._storage_manager", None
        ):
            config["STORAGE"]["LOCAL"]["DATA_DIR"] = folder
            analyzer = NewsAnalyzer(config)
            for day, clock, name in [
                (self.dates[0], "13-33", "午间"), (self.dates[0], "23-55", "午夜前"),
                (self.dates[1], "01-33", "次日"),
            ]:
                item = NewsItem(f"华为{name}", "toutiao", rank=1, url=f"https://example.org/{clock}")
                self.assertTrue(analyzer.storage_manager.save_news_data(
                    NewsData(day, clock, {"toutiao": [item]}, {"toutiao": "头条"})
                ))
                rss = RSSItem(f"华为 RSS {name}", "feed", url=f"https://example.org/rss/{clock}",
                              published_at=f"{day}T10:00:00+08:00")
                self.assertTrue(analyzer.storage_manager.save_rss_data(
                    RSSData(day, clock, {"feed": [rss]}, {"feed": "Feed"})
                ))
            with patch.object(analyzer.ctx, "generate_html", return_value=None), patch.object(
                analyzer.ctx, "create_notification_dispatcher"
            ) as factory:
                send = factory.return_value.dispatch_all
                send.side_effect = [{"telegram": False}, {"telegram": True}]
                with self.assertRaises(RuntimeError):
                    deliver(analyzer, self.dates[0], now)
                deliver(analyzer, self.dates[0], now)
                deliver(analyzer, self.dates[0], now)
                self.assertEqual(send.call_count, 2)
                payload = send.call_args.kwargs
                self.assertEqual(payload["report_type"], "2026-12-07 晚报（补发）")
                self.assertIn("华为午间", str(payload["report_data"]))
                self.assertIn("华为午夜前", str(payload["report_data"]))
                self.assertIn("午夜前", str(payload["rss_items"]))
                self.assertNotIn("次日", str(payload))
            analyzer.ctx.cleanup()
