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
