"""GitHub Actions collection and replay of dated Shanghai evening digests."""

from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from trendradar.__main__ import NewsAnalyzer
from trendradar.core import load_config
from trendradar.core.frequency import matches_word_groups
from trendradar.utils.time import report_as_of

REPORT_TIME = time(22, 33)
STATE = Path("digest-state")
SOURCES = ("news", "rss", "search")


def due_dates(dates, now):
    today = now.date().isoformat()
    if now.time() < REPORT_TIME:
        return sorted(day for day in dates if day < today)
    return sorted(day for day in dates if day <= today)


def collect_digest_updates(analyzer, day, now):
    """Compare observed ranks on the same platform across the midnight boundary."""
    first_day = date.fromisoformat(day) + timedelta(days=1)
    if first_day > now.date():
        return None
    store = analyzer.storage_manager
    baseline = store.get_today_all_data(day)
    if not baseline:
        return None

    platforms = set(analyzer.ctx.platform_ids).intersection(baseline.items)
    previous_ranks = {
        (source, item.url or item.title): item.rank
        for source in platforms for item in baseline.items[source]
    }
    rules = analyzer.ctx.load_frequency_words(analyzer.frequency_file)
    changes = {}
    current = first_day
    while current <= now.date():
        snapshot = store.get_today_all_data(current.isoformat())
        cutoff = now.strftime("%H:%M") if current == now.date() else "23:59"
        current += timedelta(days=1)
        if not snapshot:
            continue
        for source in platforms:
            for item in snapshot.items.get(source, []):
                if not matches_word_groups(item.title, *rules):
                    continue
                timeline = item.rank_timeline or [{"rank": item.rank, "time": item.last_time}]
                ranks = [
                    point["rank"] for point in timeline
                    if point["rank"] and point["time"].replace("-", ":") <= cutoff
                ]
                if not ranks:
                    continue
                best = min(ranks)
                key = (source, item.url or item.title)
                previous = previous_ranks.get(key)
                if previous is not None and previous - best < 5:
                    continue
                if key not in changes or best < changes[key]["rank"]:
                    changes[key] = {
                        "title": item.title, "source": snapshot.id_to_name.get(source, source),
                        "rank": best, "previous": previous,
                    }

    if not changes:
        return None
    ranked = sorted(changes.values(), key=lambda row: (row["rank"], row["source"], row["title"]))
    return {"as_of": f"{now.month} 月 {now.day} 日 {now:%H:%M}", "items": ranked[:5]}


def deliver(analyzer, day, now):
    store = analyzer.storage_manager
    if store.has_period_executed(day, "evening_summary", "push"):
        print(f"[晚报] {day} 已发送")
        return

    scheduled = datetime.combine(date.fromisoformat(day), REPORT_TIME, now.tzinfo)
    if analyzer.ctx.config.get("SHOW_VERSION_UPDATE"):
        analyzer._set_update_info_from_config()
    with report_as_of(scheduled):
        schedule = analyzer.ctx.create_scheduler().resolve()
        if schedule.period_key != "evening_summary" or not (schedule.push and schedule.once_push):
            raise RuntimeError("晚报配置必须启用 evening_summary 和单次推送")
        analyzer.report_mode = schedule.report_mode
        analyzer.frequency_file = schedule.frequency_file
        rss = store.get_latest_rss_data(day)
        rss_stats, rss_new, raw_rss, rss_urls = (
            analyzer._process_rss_data_by_mode(rss) if rss else (None, None, None, set())
        )
        search = store.get_search_data(day)
        search_stats, search_new = (
            analyzer._process_web_search_data_by_mode(search) if search else (None, None)
        )
        if rss:
            analyzer._rss_source_total = len(rss.id_to_name)
            analyzer._rss_source_failed = len(rss.failed_ids)
        latest = store.get_latest_crawl_data(day)
        label = f"{day} 晚报" + ("（补发）" if day < now.date().isoformat() else "")
        analyzer._execute_mode_strategy(
            analyzer._get_mode_strategy(), {}, {}, latest.failed_ids if latest else [],
            rss_items=rss_stats, rss_new_items=rss_new, raw_rss_items=raw_rss,
            rss_new_urls=rss_urls, search_items=search_stats, search_new_items=search_new,
            schedule=schedule, report_label=label,
            digest_updates=collect_digest_updates(analyzer, day, now),
        )
        if not store.has_period_executed(day, "evening_summary", "push"):
            raise RuntimeError(f"{day} 没有成功推送记录，将保留采集数据重试")


def main():
    config = load_config()
    config["STORAGE"]["LOCAL"]["DATA_DIR"] = str(STATE)
    config["STORAGE"]["BACKEND"] = "local"
    config["SCHEDULE"]["preset"] = "collect_only"
    failures = []
    collector = NewsAnalyzer(config)
    try:
        collector.run(raise_errors=True)
    except Exception as error:
        failures.append(f"采集失败: {error}")

    now = datetime.now(ZoneInfo(config["TIMEZONE"]))
    dates = {db.stem for source in SOURCES for db in (STATE / source).glob("*.db")}
    config["SCHEDULE"]["preset"] = "custom"
    receipts = STATE / "sent"
    receipts.mkdir(parents=True, exist_ok=True)
    for day in due_dates(dates, now):
        receipt = receipts / day
        if not receipt.exists():
            analyzer = NewsAnalyzer(config)
            try:
                deliver(analyzer, day, now)
                receipt.write_text(now.isoformat() + "\n", encoding="utf-8")
            except Exception as error:
                failures.append(f"{day}: {error}")
            finally:
                analyzer.ctx.cleanup()
        if receipt.exists() and day < now.date().isoformat():
            for source in SOURCES:
                (STATE / source / f"{day}.db").unlink(missing_ok=True)
    if failures:
        raise RuntimeError("；".join(failures))


if __name__ == "__main__":
    main()
