"""A readable, offline WhatsApp archive: plain HTML pages plus the original media files.

Layout on the Android phone (inside ``/sdcard/WhatsApp-Archive/<iPhone name> <date>/``)::

    index.html                 every chat, newest first
    chats/<chat>.html          the conversation (split into pages for very long chats)
    chats/<chat>.txt           the same conversation as plain text
    media/<chat>/<file>        photos, videos, voice notes and documents, unchanged

Pages are fully self-contained (no scripts, no web fonts, nothing loaded from the
internet). Photos also get a small thumbnail embedded in the page, so the conversation
reads well even in viewers that can't follow links to other files.

The archive is for reading. It can't be imported into WhatsApp; the official
"Move chats to Android" is the way to keep using chats in the app (see
``domain/whatsapp_migration.py``).

Rendering is deterministic: the same backup always gives byte-identical files, so a second
run finds them already on the phone and skips them instead of making copies.
"""

from __future__ import annotations

import base64
import html
import io
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from phonebridge.backup.categories import Category, format_size
from phonebridge.transfer.models import TransferItem
from phonebridge.transfer.whatsapp import Chat, Kind, Media, Message

log = logging.getLogger(__name__)

ARCHIVE_ROOT = "/sdcard/WhatsApp-Archive"


@dataclass(frozen=True)
class ArchiveStyle:
    """What differs between the WhatsApp and the Messages archives."""

    app: str  # "WhatsApp", "Messages"
    root: str  # Top folder on the phone
    prefix: str  # Item-id and staging-file prefix
    category: Category
    index_title: str
    index_footer: str
    page_footer: str  # "{source}" is replaced with the iPhone's name


WHATSAPP_STYLE = ArchiveStyle(
    "WhatsApp", ARCHIVE_ROOT, "wa", Category.WHATSAPP, "WhatsApp chats",
    "A read-only copy made by PhoneBridge. To keep using your chats in WhatsApp, use "
    "WhatsApp's own \"Move chats to Android\".",
    "Archived from {source} by PhoneBridge. This is a read-only copy; it isn't connected to "
    "WhatsApp.",
)

MESSAGES_STYLE = ArchiveStyle(
    "Messages", "/sdcard/Messages-Archive", "sms", Category.MESSAGES, "Messages",
    "A read-only copy of your iPhone's texts and iMessages, made by PhoneBridge. Android "
    "can't import iMessages into its Messages app, so they're kept here to read.",
    "Archived from {source} by PhoneBridge. This is a read-only copy.",
)
PAGE_SIZE = 1500  # Messages per HTML page; keeps very long chats quick to open on a phone.
THUMB_EDGE = 320
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif"}
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def safe_name(text: str, limit: int = 48) -> str:
    """A file or folder name that works on Android and Windows. Keeps accents and emoji."""
    cleaned = _UNSAFE.sub(" ", text).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:limit].rstrip(" .") or "chat"


def archive_dir(device_name: str | None, backup_date: datetime | None,
                root: str = ARCHIVE_ROOT) -> str:
    label = safe_name(device_name or "iPhone", 40)
    if backup_date is not None:
        label += f" {backup_date:%Y-%m-%d}"
    return f"{root}/{label}"


# --- Layout -----------------------------------------------------------------------------


@dataclass
class ChatLayout:
    chat: Chat
    slug: str  # Folder and page name, e.g. "0042 Amara Okafor"
    media_names: dict[int, str] = field(default_factory=dict)  # id(Media) -> file name

    @property
    def pages(self) -> int:
        return max(1, -(-len(self.chat.messages) // PAGE_SIZE))

    def page_name(self, page: int) -> str:
        return f"{self.slug}.html" if page == 1 else f"{self.slug} ({page}).html"


def plan_layout(chats: list[Chat]) -> list[ChatLayout]:
    layouts = []
    for chat in chats:
        layout = ChatLayout(chat, f"{chat.chat_id:04d} {safe_name(chat.name)}")
        taken: set[str] = set()
        for media in chat.media:
            if media.entry is None:
                continue
            name = safe_name(media.name, 120)
            stem, ext = PurePosixPath(name).stem, PurePosixPath(name).suffix
            n = 2
            while name.lower() in taken:
                name, n = f"{stem} ({n}){ext}", n + 1
            taken.add(name.lower())
            layout.media_names[id(media)] = name
        layouts.append(layout)
    return layouts


# --- Thumbnails -------------------------------------------------------------------------


def make_thumbnail(source: Path, destination: Path) -> Path | None:
    """A small JPEG for embedding in the page. Returns None if the image can't be read."""
    try:
        import pillow_heif
        from PIL import Image, ImageOps

        pillow_heif.register_heif_opener()
        with Image.open(source) as image:
            image = ImageOps.exif_transpose(image)
            image.thumbnail((THUMB_EDGE, THUMB_EDGE))
            out = io.BytesIO()
            image.convert("RGB").save(out, "JPEG", quality=72, optimize=True)
    except Exception as exc:  # noqa: BLE001 - a thumbnail is a nice-to-have
        log.info("No thumbnail for %s: %s", source.name, type(exc).__name__)
        return None
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(out.getvalue())
    return destination


def _is_image(media: Media) -> bool:
    return PurePosixPath(media.name).suffix.lower() in IMAGE_EXTENSIONS


# --- HTML -------------------------------------------------------------------------------

_CSS = """
:root{color-scheme:light dark;--bg:#f3f4f6;--card:#fff;--text:#14161a;--muted:#5b6472;
--mine:#dbe7ff;--theirs:#fff;--line:#e1e4ea;--accent:#2557d6}
@media (prefers-color-scheme:dark){:root{--bg:#111318;--card:#1a1d24;--text:#eceef2;
--muted:#9aa2b1;--mine:#1f3157;--theirs:#1f232b;--line:#2c313b;--accent:#8fb0ff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header{position:sticky;top:0;background:var(--card);border-bottom:1px solid var(--line);
padding:12px 16px;z-index:1}
header h1{font-size:18px;margin:0}
header p{margin:2px 0 0;color:var(--muted);font-size:13px}
a{color:var(--accent)}
main{max-width:760px;margin:0 auto;padding:12px 12px 40px}
.day{text-align:center;margin:18px 0 8px}
.day span{background:var(--card);color:var(--muted);font-size:12px;padding:3px 10px;
border-radius:10px;border:1px solid var(--line)}
.msg{display:flex;margin:3px 0}
.msg.me{justify-content:flex-end}
.bubble{max-width:82%;background:var(--theirs);border:1px solid var(--line);
border-radius:14px;padding:6px 10px 4px;overflow-wrap:anywhere}
.me .bubble{background:var(--mine);border-color:transparent}
.who{font-size:12px;font-weight:600;color:var(--accent);margin-bottom:2px}
.text{white-space:pre-wrap}
.time{font-size:11px;color:var(--muted);text-align:right;margin-top:2px}
.event{text-align:center;color:var(--muted);font-size:13px;margin:8px 0}
.note{color:var(--muted);font-style:italic}
.thumb{display:block;max-width:100%;border-radius:10px;margin:2px 0 4px}
.file{display:inline-block;padding:6px 10px;border:1px solid var(--line);border-radius:10px;
text-decoration:none;margin:2px 0}
audio,video{max-width:100%;margin:2px 0}
nav.pages{display:flex;justify-content:space-between;margin:16px 0}
ul.chats{list-style:none;padding:0;margin:0}
ul.chats li{background:var(--card);border:1px solid var(--line);border-radius:12px;
margin:8px 0}
ul.chats a{display:block;padding:10px 14px;text-decoration:none;color:var(--text)}
ul.chats small{display:block;color:var(--muted)}
footer{color:var(--muted);font-size:12px;text-align:center;margin-top:24px}
"""


def _e(text: str) -> str:
    return html.escape(text, quote=True)


def _url(*parts: str) -> str:
    return "/".join(quote(p) for p in parts)


def _page(title: str, subtitle: str, body: str) -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{_e(title)}</title><style>{_CSS}</style></head><body>"
        f"<header><h1>{_e(title)}</h1><p>{_e(subtitle)}</p></header>"
        f"<main>{body}</main></body></html>\n"
    )


def _local(when: datetime | None) -> datetime | None:
    return when.astimezone() if when is not None else None


def _day(when: datetime | None) -> str:
    local = _local(when)
    return f"{local:%A} {local.day} {local:%B %Y}" if local else "Unknown date"


def _range(chat: Chat) -> str:
    first, last = _local(chat.first), _local(chat.last)
    count = len(chat.messages)
    counted = f"{count:,} message{'' if count == 1 else 's'}"
    if not first or not last:
        return counted
    span = (f"{first:%d %b %Y}" if f"{first:%d %b %Y}" == f"{last:%d %b %Y}"
            else f"{first:%d %b %Y} – {last:%d %b %Y}")
    return f"{counted} · {span}"


_LABELS = {Kind.IMAGE: "Photo", Kind.VIDEO: "Video", Kind.AUDIO: "Voice message",
           Kind.DOCUMENT: "Document", Kind.GIF: "GIF", Kind.STICKER: "Sticker",
           Kind.CONTACT: "Contact", Kind.LOCATION: "Location", Kind.LINK: "Link"}


def _media_html(message: Message, layout: ChatLayout, thumb: Callable[[Media], bytes | None]) -> str:
    media = message.media
    assert media is not None
    label = _LABELS.get(message.kind, "Attachment")
    name = layout.media_names.get(id(media))
    if name is None:
        return f'<div class="note">{label} (not in the iPhone backup)</div>'
    href = _url("..", "media", layout.slug, name)
    size = f" · {format_size(media.size)}" if media.size else ""
    if message.kind in (Kind.AUDIO,):
        hint = ""
        if name.lower().endswith(".caf"):  # iMessage audio: phone browsers can't play it.
            hint = ('<div class="note">Recorded on an iPhone: if it doesn\'t play here, '
                    'open it with a media player such as VLC.</div>')
        return (f'<audio controls preload="none" src="{href}"></audio>'
                f'<div><a class="file" href="{href}">{label}{size}</a></div>{hint}')
    if message.kind in (Kind.VIDEO, Kind.GIF):
        return (f'<video controls preload="none" src="{href}"></video>'
                f'<div><a class="file" href="{href}">{label}{size}</a></div>')
    data = thumb(media) if _is_image(media) else None
    if data:
        b64 = base64.b64encode(data).decode("ascii")
        return (f'<a href="{href}"><img class="thumb" alt="{label}" '
                f'src="data:image/jpeg;base64,{b64}"></a>')
    title = media.title or name
    return f'<a class="file" href="{href}">📎 {_e(title)}{size}</a>'


def _message_html(message: Message, layout: ChatLayout, thumb) -> str:
    if message.kind is Kind.EVENT:
        return f'<div class="event">{_e(message.text) or "Group update"}</div>'
    parts = []
    if layout.chat.is_group and not message.from_me and message.sender:
        parts.append(f'<div class="who">{_e(message.sender)}</div>')
    if message.kind is Kind.DELETED:
        parts.append('<div class="note">This message was deleted</div>')
    elif message.media is not None:
        parts.append(_media_html(message, layout, thumb))
    elif message.kind is Kind.LOCATION and message.latitude is not None:
        lat, lon = message.latitude, message.longitude
        parts.append(f'<a class="file" href="https://maps.google.com/?q={lat:.6f},{lon:.6f}">'
                     f"📍 Location {lat:.5f}, {lon:.5f}</a>")
    if message.text and message.kind is not Kind.DELETED:
        caption_kind = message.media is not None
        cls = "text note" if message.kind is Kind.CONTACT and not caption_kind else "text"
        prefix = "Contact: " if message.kind is Kind.CONTACT else ""
        parts.append(f'<div class="{cls}" dir="auto">{prefix}{_e(message.text)}</div>')
    if not parts:
        parts.append(f'<div class="note">{_LABELS.get(message.kind, "Message")}</div>')
    local = _local(message.when)
    parts.append(f'<div class="time">{local:%H:%M}</div>' if local else "")
    side = "msg me" if message.from_me else "msg"
    return f'<div class="{side}"><div class="bubble">{"".join(parts)}</div></div>'


def render_chat_page(layout: ChatLayout, page: int, thumb, source: str,
                     style: ArchiveStyle = WHATSAPP_STYLE) -> str:
    chat = layout.chat
    messages = chat.messages[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    out = []
    nav = []
    if page > 1:
        nav.append(f'<a href="{_url(layout.page_name(page - 1))}">← Earlier messages</a>')
    else:
        nav.append(f'<a href="{_url("..", "index.html")}">← All chats</a>')
    if page < layout.pages:
        nav.append(f'<a href="{_url(layout.page_name(page + 1))}">Later messages →</a>')
    nav_html = f'<nav class="pages">{"".join(nav)}</nav>'
    out.append(nav_html)
    current_day = None
    for message in messages:
        day = _day(message.when)
        if day != current_day:
            out.append(f'<div class="day"><span>{_e(day)}</span></div>')
            current_day = day
        out.append(_message_html(message, layout, thumb))
    out.append(nav_html)
    out.append(f"<footer>{_e(style.page_footer.format(source=source))}</footer>")
    subtitle = _range(chat)
    if layout.pages > 1:
        subtitle += f" · page {page} of {layout.pages}"
    return _page(chat.name, subtitle, "".join(out))


def render_index(layouts: list[ChatLayout], source: str,
                 style: ArchiveStyle = WHATSAPP_STYLE) -> str:
    items = []
    for layout in layouts:
        chat = layout.chat
        kind = "Group · " if chat.is_group else ""
        items.append(
            f'<li><a href="{_url("chats", layout.page_name(1))}">{_e(chat.name)}'
            f"<small>{kind}{_e(_range(chat))}</small></a></li>"
        )
    total = sum(len(lay.chat.messages) for lay in layouts)
    body = f'<ul class="chats">{"".join(items)}</ul><footer>{_e(style.index_footer)}</footer>'
    return _page(style.index_title, f"From {source} · {len(layouts):,} chats · {total:,} messages",
                 body)


def render_text(layout: ChatLayout) -> str:
    """Chat-export-style plain text, for any viewer and for searching."""
    lines = []
    for message in layout.chat.messages:
        local = _local(message.when)
        stamp = f"{local:%d/%m/%Y, %H:%M}" if local else "--/--/----, --:--"
        who = "You" if message.from_me else (message.sender or layout.chat.name)
        if message.kind is Kind.EVENT:
            lines.append(f"{stamp} - {message.text}")
            continue
        if message.kind is Kind.DELETED:
            body = "This message was deleted"
        elif message.media is not None:
            name = layout.media_names.get(id(message.media))
            label = _LABELS.get(message.kind, "Attachment")
            body = (f"<{label}: media/{layout.slug}/{name}>" if name
                    else f"<{label} not in the iPhone backup>")
            if message.text:
                body += f" {message.text}"
        elif message.kind is Kind.LOCATION and message.latitude is not None:
            body = f"Location: https://maps.google.com/?q={message.latitude:.6f},{message.longitude:.6f}"
        elif message.kind is Kind.CONTACT:
            body = f"Contact: {message.text}" if message.text else "<Contact>"
        else:
            body = message.text or f"<{_LABELS.get(message.kind, 'Message')}>"
        lines.append(f"{stamp} - {who}: {body}")
    return "\r\n".join(lines) + "\r\n"


# --- Transfer items ---------------------------------------------------------------------


@dataclass(frozen=True)
class ArchiveSummary:
    chats: int
    messages: int
    media_files: int
    media_missing: int
    folder: str


def build_whatsapp_items(backup, chats: list[Chat], work_dir: Path, source: str,
                         dest_root: str) -> tuple[list[TransferItem], ArchiveSummary]:
    return build_archive_items(backup, chats, work_dir, source, dest_root, WHATSAPP_STYLE)


def build_archive_items(backup, chats: list[Chat], work_dir: Path, source: str,
                        dest_root: str, style: ArchiveStyle
                        ) -> tuple[list[TransferItem], ArchiveSummary]:
    """Every file of the archive as a transfer item: media first (so page thumbnails can
    reuse them), then the chat pages, and the index last."""
    layouts = plan_layout(chats)
    thumbs_dir = work_dir / f"{style.prefix}-thumbs"
    items: list[TransferItem] = []

    def thumb_path(media: Media) -> Path:
        return thumbs_dir / f"{media.entry.file_id}.jpg"

    def thumb_for(staging: Path) -> Callable[[Media], bytes | None]:
        def thumb(media: Media) -> bytes | None:
            if media.entry is None:
                return None
            cached = thumb_path(media)
            if not cached.exists():
                temp = staging / f"thumbsrc-{media.entry.file_id}{PurePosixPath(media.name).suffix}"
                temp.unlink(missing_ok=True)
                try:
                    backup.extract(media.entry, temp)
                    make_thumbnail(temp, cached)
                except (OSError, ValueError) as exc:
                    log.info("Couldn't read an attachment for a thumbnail: %s", type(exc).__name__)
                finally:
                    temp.unlink(missing_ok=True)
            return cached.read_bytes() if cached.exists() else None
        return thumb

    missing = 0
    for layout in layouts:
        for media in layout.chat.media:
            name = layout.media_names.get(id(media))
            if name is None:
                missing += 1
                continue
            items.append(_media_item(backup, media, name, layout, dest_root, thumb_path, style))

    for layout in layouts:
        chat = layout.chat
        for page in range(1, layout.pages + 1):
            def prepare(staging: Path, layout=layout, page=page) -> Path:
                out = staging / f"{style.prefix}-page-{layout.chat.chat_id}-{page}.html"
                out.write_bytes(render_chat_page(layout, page, thumb_for(staging), source, style)
                                .encode("utf-8"))
                return out

            count = len(chat.messages[(page - 1) * PAGE_SIZE: page * PAGE_SIZE])
            images = sum(1 for m in chat.messages[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
                         if m.media is not None and _is_image(m.media))
            items.append(TransferItem(
                item_id=f"{style.prefix}:page:{chat.chat_id}:{page}", category=style.category,
                label=f"{style.app} chat: {chat.name}" + (f" (page {page})" if page > 1 else ""),
                dest_dir=f"{dest_root}/chats", dest_name=layout.page_name(page),
                estimated_bytes=count * 400 + images * 20_000 + 4000, prepare=prepare,
            ))

        def prepare_text(staging: Path, layout=layout) -> Path:
            out = staging / f"{style.prefix}-text-{layout.chat.chat_id}.txt"
            out.write_bytes(render_text(layout).encode("utf-8"))
            return out

        items.append(TransferItem(
            item_id=f"{style.prefix}:text:{chat.chat_id}", category=style.category,
            label=f"{style.app} chat as text: {chat.name}", dest_dir=f"{dest_root}/chats",
            dest_name=f"{layout.slug}.txt", estimated_bytes=len(chat.messages) * 120,
            prepare=prepare_text,
        ))

    def prepare_index(staging: Path) -> Path:
        out = staging / f"{style.prefix}-index.html"
        out.write_bytes(render_index(layouts, source, style).encode("utf-8"))
        return out

    if layouts:
        items.append(TransferItem(
            item_id=f"{style.prefix}:index", category=style.category,
            label=f"{style.app} archive index",
            dest_dir=dest_root, dest_name="index.html", estimated_bytes=2000 + 200 * len(layouts),
            prepare=prepare_index, note="Open index.html to read your chats",
        ))

    summary = ArchiveSummary(
        chats=len(layouts), messages=sum(len(c.messages) for c in chats),
        media_files=sum(len(lay.media_names) for lay in layouts), media_missing=missing,
        folder=dest_root,
    )
    log.info(style.app + " archive planned: %d chats, %d media files (%d not in the backup)",
             summary.chats, summary.media_files, summary.media_missing)
    return items, summary


def _media_item(backup, media: Media, name: str, layout: ChatLayout, dest_root: str,
                thumb_path: Callable[[Media], Path], style: ArchiveStyle) -> TransferItem:
    entry = media.entry
    assert entry is not None

    def prepare(staging: Path) -> Path:
        out = staging / f"{style.prefix}-media-{entry.file_id}{PurePosixPath(name).suffix}"
        out.unlink(missing_ok=True)
        backup.extract(entry, out)
        if _is_image(media) and not thumb_path(media).exists():
            make_thumbnail(out, thumb_path(media))
        return out

    return TransferItem(
        item_id=f"{style.prefix}:media:{entry.file_id}", category=style.category,
        label=f"{style.app} {_LABELS.get(_kind_for(media), 'attachment').lower()}: {layout.chat.name}",
        dest_dir=f"{dest_root}/media/{layout.slug}", dest_name=name,
        estimated_bytes=entry.size, prepare=prepare,
    )


def _kind_for(media: Media) -> Kind:
    ext = PurePosixPath(media.name).suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return Kind.IMAGE
    if ext in {".mp4", ".mov", ".3gp"}:
        return Kind.VIDEO
    if ext in {".opus", ".m4a", ".aac", ".mp3", ".amr", ".ogg", ".caf", ".wav"}:
        return Kind.AUDIO
    return Kind.DOCUMENT
