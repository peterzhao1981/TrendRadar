import os
import tempfile
import unittest
from unittest.mock import Mock, patch
from datetime import datetime
from zoneinfo import ZoneInfo

with patch.dict(os.environ, {"LITELLM_LOCAL_MODEL_COST_MAP": "True"}):
    from trendradar.commands.evening_digest import deliver, due_dates, collect_digest_updates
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
                updates = payload["report_data"]["digest_updates"]
                self.assertIn("华为次日", str(updates))
                self.assertNotIn("次日", str(payload["report_data"]["stats"]))
                self.assertNotIn("次日", str(payload["rss_items"]))
                batches = analyzer.ctx.split_content(payload["report_data"], "telegram",
                                                     report_type=payload["report_type"])
                self.assertIn("截至 12 月 8 日 11:42 的新进展", batches[-1])
                self.assertIn("新上榜", batches[-1])
                self.assertLess(batches[-1].index("新进展"), batches[-1].index("华为次日"))
                send.side_effect = None
                send.return_value = {"telegram": True}
                deliver(analyzer, self.dates[1], now.replace(hour=22, minute=33))
                today = send.call_args.kwargs["report_data"]
                self.assertIn("华为次日", str(today["stats"]))
                self.assertNotIn("digest_updates", today)
            analyzer.ctx.cleanup()

    def test_changes_use_observed_peak_and_skip_minor_moves_and_missing_samples(self):
        def item(title, rank, history=()):
            return NewsItem(title, "toutiao", rank=rank, last_time="09-00", url="/" + title,
                            rank_timeline=[{"rank": r, "time": t} for t, r in history])

        now = datetime.fromisoformat("2026-12-08T11:42:00+08:00")
        analyzer = Mock()
        analyzer.ctx.platform_ids = ["toutiao"]
        analyzer.ctx.load_frequency_words.return_value = (
            [{"required": [], "normal": ["华为"]}], [], [],
        )
        baseline = NewsData(self.dates[0], "23-33", {"toutiao": [
            item("华为甲", 9), item("华为乙", 8), item("华为丙", 3),
        ]})
        later = NewsData(self.dates[1], "11-40", {"toutiao": [
            item("华为甲", 7, [("06-00", 4), ("11-40", 7)]),
            item("华为乙", 4), item("华为丙", 3),
            item("华为新", 1), item("其他话题", 2),
            item("华为未来", 1, [("12-33", 1)]),
        ]})
        read = analyzer.storage_manager.get_today_all_data
        read.side_effect = [baseline, later]
        updates = collect_digest_updates(analyzer, self.dates[0], now)
        self.assertEqual([(r["title"], r["previous"], r["rank"]) for r in updates["items"]],
                         [("华为新", None, 1), ("华为甲", 9, 4)])
        read.side_effect = [baseline, None]
        self.assertIsNone(collect_digest_updates(analyzer, self.dates[0], now))
        read.reset_mock()
        self.assertIsNone(collect_digest_updates(analyzer, self.dates[1], now))
        read.assert_not_called()
