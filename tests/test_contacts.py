"""iPhone address book to vCard."""

from phonebridge.simulator.iphone import _address_book
from phonebridge.transfer.contacts import (
    Contact,
    _fold,
    build_contacts_item,
    clean_label,
    read_contacts,
    to_vcard,
    write_vcf,
)


def load(tmp_path):
    book, images = _address_book()
    (tmp_path / "ab.sqlitedb").write_bytes(book)
    (tmp_path / "img.sqlitedb").write_bytes(images)
    return read_contacts(tmp_path / "ab.sqlitedb", tmp_path / "img.sqlitedb")


def by_first(contacts, first):
    return next(c for c in contacts if c.first == first)


def test_reads_every_non_empty_contact(tmp_path):
    contacts = load(tmp_path)
    assert len(contacts) == 25  # 26 records, one completely empty.
    assert by_first(contacts, "李").last == "雷"
    assert any(c.organization == "Corner Pizza" and not c.first for c in contacts)


def test_labels_phones_emails_addresses_and_photo(tmp_path):
    jose = by_first(load(tmp_path), "José")
    assert jose.phones == [("Mobile", "+44 7700 900002"), ("Gym locker", "+34 600 000 000")]
    assert jose.emails == [("Work", "person2@example.com")]
    assert jose.addresses[0].city == "Manchester"
    assert jose.prefix == "Dr." and jose.job_title == "Surgeon"
    amara = by_first(load(tmp_path), "Amara")
    assert amara.photo_jpeg[:2] == b"\xff\xd8"
    assert amara.birthday == "2000-01-01"


def test_vcard_escapes_and_types(tmp_path):
    priya = by_first(load(tmp_path), "Priya")
    card = to_vcard(priya)
    assert card.startswith("BEGIN:VCARD\r\nVERSION:3.0\r\n")
    assert r"ORG:Acme\; Sons\, Ltd" in card
    assert "NOTE:Line one\\nLine two" in card
    assert "TEL;TYPE=CELL:+44 7700 900004" in card
    assert r"ADR;TYPE=HOME:;;4 High St\; Flat 2;Manchester" in card
    assert card.endswith("END:VCARD\r\n")


def test_custom_label_is_kept():
    card = to_vcard(Contact(first="A", phones=[("Gym locker", "1")]))
    assert "TEL;TYPE=Gym locker:1" in card


def test_long_lines_are_folded_without_splitting_characters():
    line = "NOTE:" + "é" * 100
    folded = _fold(line)
    for part in folded.split("\r\n"):
        assert len(part.encode("utf-8")) <= 75
    assert folded.replace("\r\n ", "") == line


def test_clean_label():
    assert clean_label("_$!<HomeFAX>!$_") == "HomeFAX"
    assert clean_label("Custom") == "Custom"
    assert clean_label(None) is None


def test_write_vcf_and_item(tmp_path):
    contacts = load(tmp_path)
    path = write_vcf(contacts, tmp_path / "out" / "c.vcf")
    text = path.read_bytes().decode("utf-8")
    assert text.count("BEGIN:VCARD") == 25
    item = build_contacts_item(contacts)
    staged = item.prepare(tmp_path)
    assert staged.read_bytes() == text.encode("utf-8")
    assert item.dest_name == "iPhone contacts.vcf"
    assert build_contacts_item([]) is None


def test_missing_columns_are_tolerated(tmp_path):
    import sqlite3

    db = sqlite3.connect(tmp_path / "old.sqlitedb")
    db.executescript("""
        CREATE TABLE ABPerson (ROWID INTEGER PRIMARY KEY, First TEXT, Last TEXT);
        CREATE TABLE ABMultiValue (UID INTEGER PRIMARY KEY, record_id INTEGER, property INTEGER,
            label INTEGER, value TEXT);
        INSERT INTO ABPerson VALUES (1, 'Old', 'Schema');
        INSERT INTO ABMultiValue VALUES (1, 1, 3, NULL, '123');
    """)
    db.commit()
    db.close()
    [contact] = read_contacts(tmp_path / "old.sqlitedb")
    assert contact.display_name == "Old Schema"
    assert contact.phones == [(None, "123")]
