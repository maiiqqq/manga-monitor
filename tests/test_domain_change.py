from unittest.mock import Mock

import pytest
from bs4 import BeautifulSoup

import go_manga_monitor as gm
from delivery_ledger import DeliveryLedger, event_key

OLD = "https://www.go-manga.com/magic-emperor/"
NEW = "https://www.go-mangax.com/magic-emperor/"


def listing(*links):
    cards = "".join(f'<div class="bsx"><a href="{link}"><div class="tt">Magic Emperor</div></a>'
                    '<div class="epxs">ตอนที่ 942</div></div>' for link in links)
    return BeautifulSoup(cards, "html.parser")


def test_new_domain_cards_keep_old_state_and_delivery_identity(tmp_path):
    state_path = tmp_path / "state.json"
    state_path.write_text('{"' + OLD + '": {"last_chapter": "940"}}')
    state = gm.StateManager(state_path)
    scraper = gm.GoMangaScraper()
    scraper._get = Mock(return_value=listing(NEW, "/magic-emperor/", OLD, OLD.replace(".com", ".com.example.net")))
    cards = scraper.scrape_list_page(pages=1)
    assert [card["url"] for card in cards] == [OLD]
    assert cards[0]["latest_chapter_url"] == NEW
    assert state.get_last_chapter(cards[0]["url"]) == "940"
    ledger = DeliveryLedger(None, "scope")
    assert event_key(ledger.item("card", cards[0]["url"], "942", "Magic Emperor")) == event_key(
        ledger.item("card", OLD, "942", "Magic Emperor"))
    scraper._get.assert_called_once_with("https://www.go-mangax.com/manga/?order=update")


def test_legacy_detail_id_fetches_and_links_to_new_host():
    scraper = gm.GoMangaScraper()
    response = Mock(text='<h1>Magic Emperor</h1><ul id="chapterlist"><li>'
                         '<a href="/magic-emperor-chapter-942/">ตอนที่ 942</a></li></ul>')
    scraper.session.get = Mock(return_value=response)
    detail = scraper.scrape_manga_detail(OLD)
    assert detail.url == OLD
    assert detail.chapters[0].url == "https://www.go-mangax.com/magic-emperor-chapter-942/"
    scraper.session.get.assert_called_once_with(NEW, timeout=gm.REQUEST_TIMEOUT)


def test_empty_first_page_is_not_a_successful_scan():
    scraper = gm.GoMangaScraper()
    scraper._get = Mock(return_value=listing())
    with pytest.raises(RuntimeError, match="no manga"):
        scraper.scrape_list_page(pages=1)


def test_metadata_ignores_css_and_uses_only_known_labels():
    scraper = gm.GoMangaScraper()
    scraper._get = Mock(return_value=BeautifulSoup("""
      <style>span.statusind.Ongoing{display:none} .MANGA {color:red}</style>
      <h1>อ่านมังงะ Manga 2026</h1><div class="tsinfo">
      <div class="imptdt">Status <i>Ongoing</i></div>
      <div class="imptdt">Type <i>Manhua</i></div></div>
      <ul id="chapterlist"><li><a href="/magic-emperor-942/">ตอนที่ 942</a></li></ul>
    """, "html.parser"))
    detail = scraper.scrape_manga_detail(OLD)
    assert detail.status == "Ongoing"
    assert detail.type_ == "MANHUA"


def test_long_photo_caption_never_splits_an_html_link():
    encoded_slug = "%e0%b8%95%e0%b8%ad%e0%b8%99%e0%b8%97%e0%b8%b5%e0%b9%88"
    chapters = [gm.Chapter(str(n), str(n), NEW + encoded_slug + str(n), "2026-11-30")
                for n in range(264, 276)]
    manga = gm.Manga("Drako & company", OLD, "275", chapters[-1].url,
                     "2026-11-30", "MANHUA", "Ongoing", "6.1", "", chapters)
    notifier = gm.TelegramNotifier("dummy", "dummy")
    caption = notifier.format_update_caption({"manga": manga, "new_chapters": chapters,
                                              "previous_chapter": "263"})
    assert len(caption) <= 1024
    assert caption.count("<a href=") == caption.count("</a>")
    assert "264" in caption and "275" in caption


def test_cover_upload_sends_downloaded_bytes_not_a_remote_url(monkeypatch):
    monkeypatch.delenv('BACKFILL_DRYRUN', raising=False)
    cover = "https://www.go-mangax.com/wp-content/uploads/drako.jpg"
    data = b"\xff\xd8\xff" + b"fixture-photo"
    image = Mock(status_code=200, headers={"Content-Type": "image/jpeg"})
    image.iter_content.return_value = [data]
    request = Mock(return_value=image)
    post = Mock(return_value=Mock(status_code=200, json=lambda: {"ok": True, "result": {"message_id": 7}}))
    monkeypatch.setattr(gm.requests, "get", request)
    monkeypatch.setattr(gm.requests, "post", post)
    notifier = gm.TelegramNotifier("dummy", "dummy")
    assert notifier.send_photo(cover, "<b>test</b>")
    assert request.call_args.args[0] == cover
    assert request.call_args.kwargs["allow_redirects"] is False
    assert post.call_args.kwargs["files"]["photo"][1] == data
    assert post.call_args.kwargs["data"]["caption"] == "<b>test</b>"
    assert notifier.last_result.message_id == 7


def test_cover_download_failure_is_definitely_not_a_sent_photo(monkeypatch):
    monkeypatch.delenv('BACKFILL_DRYRUN', raising=False)
    image = Mock(status_code=403)
    monkeypatch.setattr(gm.requests, "get", Mock(return_value=image))
    post = Mock(side_effect=AssertionError("must not post unavailable image"))
    monkeypatch.setattr(gm.requests, "post", post)
    notifier = gm.TelegramNotifier("dummy", "dummy")
    assert not notifier.send_photo("https://www.go-mangax.com/wp-content/uploads/not-found.jpg", "test")
    assert notifier.last_result.state == "rejected"
    post.assert_not_called()

def test_dry_run_cannot_download_a_cover_or_post_to_telegram(monkeypatch):
    monkeypatch.setenv("BACKFILL_DRYRUN", "true")
    fetch = Mock()
    post = Mock()
    monkeypatch.setattr(gm.requests, "get", fetch)
    monkeypatch.setattr(gm.requests, "post", post)
    notifier = gm.TelegramNotifier("dummy", "dummy")
    assert not notifier.send_photo("https://www.go-mangax.com/wp-content/uploads/cover.jpg", "test")
    fetch.assert_not_called()
    post.assert_not_called()


def test_webp_served_at_jpg_url_is_uploaded_as_jpeg(monkeypatch):
    from io import BytesIO
    from PIL import Image

    raw = BytesIO()
    Image.new("RGB", (100, 140), "blue").save(raw, format="WEBP")
    response = Mock(status_code=200, headers={"Content-Type": "image/webp"})
    response.iter_content.return_value = [raw.getvalue()]
    monkeypatch.setattr(gm.requests, "get", Mock(return_value=response))
    cover = gm.TelegramNotifier.fetch_source_cover(
        "https://www.go-mangax.com/wp-content/uploads/drako.jpg")
    assert cover and cover[0] == "cover.jpg" and cover[2] == "image/jpeg"
    assert cover[1].startswith(b"\xff\xd8\xff")
    with Image.open(BytesIO(cover[1])) as image:
        assert image.size == (100, 140)
