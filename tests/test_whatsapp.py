"""Reading WhatsApp chats and turning them into a readable archive."""

import sqlite3
from datetime import datetime, timezone

import pytest

from phonebridge.backup.reader import PlainBackup, read_backup_info
from phonebridge.domain.devices import AndroidInfo, AndroidStatus
from phonebridge.domain.whatsapp_migration import CheckState, migration_guide
from phonebridge.simulator.iphone import cached_library, write_backup
from phonebridge.simulator.whatsapp import HTML_TEXT, LONG_CHAT_MESSAGES, SECRET_TEXT
from phonebridge.transfer.whatsapp import Kind, load_chats, read_chats
from phonebridge.transfer.whatsapp_archive import (
    PAGE_SIZE,
    archive_dir,
    build_whatsapp_items,
    plan_layout,
    render_chat_page,
    render_index,
    render_text,
    safe_name,
)


@pytest.fixture(scope="module")
def backup(tmp_path_factory):
    folder = tmp_path_factory.mktemp("backup")
    write_backup(folder, cached_library(), encrypted=False)
    opened = PlainBackup(read_backup_info(folder))
    yield opened
    opened.close()


@pytest.fixture(scope="module")
def chats(backup, tmp_path_factory):
    return load_chats(backup, tmp_path_factory.mktemp("wa"))


def by_name(chats, name):
    return next(c for c in chats if c.name == name)


def test_reads_chats_newest_first_without_status(chats):
    assert [c.name for c in chats] == ["Pepe", "Family 🏡", "Amara Okafor", "Long chat"]


def test_message_kinds_and_media(chats):
    amara = by_name(chats, "Amara Okafor")
    kinds = [m.kind for m in amara.messages]
    assert Kind.IMAGE in kinds and Kind.AUDIO in kinds and Kind.DOCUMENT in kinds
    assert Kind.DELETED in kinds and Kind.LOCATION in kinds and Kind.CONTACT in kinds
    assert len(amara.messages) == 11  # The call record is left out.
    missing = [m for m in amara.messages if m.media and m.media.entry is None]
    assert len(missing) == 1
    document = next(m for m in amara.messages if m.kind is Kind.DOCUMENT)
    assert document.media.title == "Saturday menu.pdf" and document.from_me
    location = next(m for m in amara.messages if m.kind is Kind.LOCATION)
    assert location.latitude == pytest.approx(51.507351)


def test_group_senders_and_fallback_names(chats):
    group = by_name(chats, "Family 🏡")
    assert group.is_group
    senders = {m.sender for m in group.messages if not m.from_me and m.kind is not Kind.EVENT}
    assert senders == {"Amara Okafor", "+447700900003"}
    assert by_name(chats, "Pepe").jid.startswith("34600")  # Push name used as chat name.


def test_dates_are_utc_from_apple_epoch(chats):
    first = by_name(chats, "Amara Okafor").messages[0]
    assert first.when == datetime(2024, 3, 1, 9, 0, tzinfo=timezone.utc)


def test_tolerates_old_schema(tmp_path):
    db = sqlite3.connect(tmp_path / "c.sqlite")
    db.executescript("""
        CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT);
        CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZTEXT TEXT,
            ZISFROMME INTEGER);
        INSERT INTO ZWACHATSESSION VALUES (1, '447700900123@s.whatsapp.net');
        INSERT INTO ZWAMESSAGE VALUES (1, 1, 'hello', 0);
    """)
    db.commit()
    db.close()
    [chat] = read_chats(tmp_path / "c.sqlite", lambda _p: None)
    assert chat.name == "+447700900123"
    assert chat.messages[0].text == "hello" and chat.messages[0].when is None


def test_database_without_chat_tables(tmp_path):
    sqlite3.connect(tmp_path / "e.sqlite").close()
    assert read_chats(tmp_path / "e.sqlite", lambda _p: None) == []


def test_chats_are_not_logged(backup, tmp_path, caplog):
    caplog.set_level("DEBUG")
    chats = load_chats(backup, tmp_path)
    items, _ = build_whatsapp_items(backup, chats, tmp_path / "w", "iPhone", "/sdcard/x")
    for item in items:
        item.prepare(tmp_path)
    assert SECRET_TEXT not in caplog.text and "Saturday?" not in caplog.text
    assert not (tmp_path / "ChatStorage.sqlite").exists()  # The extracted copy is removed.


def test_safe_names():
    assert safe_name('a/b:c*?"<>|d') == "a b c d"
    assert safe_name("Family 🏡") == "Family 🏡"
    assert safe_name("...") == "chat"
    assert len(safe_name("x" * 200)) == 48
    when = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert archive_dir("Sam's iPhone", when) == "/sdcard/WhatsApp-Archive/Sam's iPhone 2026-12-01"
    assert archive_dir(None, None) == "/sdcard/WhatsApp-Archive/iPhone"


def test_html_escapes_everything(chats):
    layout = next(lay for lay in plan_layout(chats) if lay.chat.name == "Amara Okafor")
    page = render_chat_page(layout, 1, lambda _m: None, "<iPhone>")
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "&lt;iPhone&gt;" in page
    assert HTML_TEXT not in page


def test_long_chat_is_paged(chats):
    layout = next(lay for lay in plan_layout(chats) if lay.chat.name == "Long chat")
    assert layout.pages == -(-LONG_CHAT_MESSAGES // PAGE_SIZE)
    first = render_chat_page(layout, 1, lambda _m: None, "iPhone")
    last = render_chat_page(layout, layout.pages, lambda _m: None, "iPhone")
    assert "Later messages" in first and "All chats" in first
    assert "Earlier messages" in last and "Later messages" not in last


def test_index_and_text(chats):
    layouts = plan_layout(chats)
    index = render_index(layouts, "Sam's iPhone")
    assert "4 chats" in index and "chats/0002%20Family%20%F0%9F%8F%A1.html" in index
    text = render_text(next(lay for lay in layouts if lay.chat.name == "Amara Okafor"))
    assert "You: Yes! See you at 10" in text
    assert "<Voice message: media/0001 Amara Okafor/voice-0001.opus>" in text
    assert "Contact: José Núñez" in text


def test_rendering_is_deterministic(backup, chats, tmp_path):
    def render(folder):
        folder.mkdir()
        items, _ = build_whatsapp_items(backup, chats, folder / "work", "iPhone", "/sdcard/x")
        return {i.item_id: i.prepare(folder).read_bytes() for i in items}

    assert render(tmp_path / "a") == render(tmp_path / "b")


def test_migration_guide():
    old = migration_guide(AndroidInfo("s", AndroidStatus.READY, android_version="11", sdk=30))
    assert old.possible is False and old.checks[0].state is CheckState.PROBLEM
    new = migration_guide(AndroidInfo("s", AndroidStatus.READY, android_version="12", sdk=31))
    assert new.possible is None and new.checks[0].state is CheckState.OK
    assert "factory reset" in new.warning
