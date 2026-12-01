"""What a to-do's output file is (central task T-41, D5), from its first bytes, never from the name or the type the
browser sends; the name only tells Office documents apart once the bytes say ZIP or old Office.

    kind(filename, data) -> (content type, None) or (None, why it is refused)

Kept: PNG, JPEG, WebP, PDF, ZIP, Office Open XML (.docx .xlsx .pptx), OpenDocument (.odt .ods .odp), old Office
(.doc .xls .ppt .msg), RTF and UTF-8 text (.txt .md .csv .tsv .json .log .xml .yaml .yml) with no NUL bytes.
Refused with a reason: GIF, video, audio, programs, and anything else.
Images and PDFs are shown in the browser (`INLINE`); every other kind downloads. ZIPs are never opened here.
"""
import os
import urllib.parse

MAX_SIZE = 4 * 1024 * 1024           # the request cap (attachments.MAX_SIZE): one upload carries at most this
MAX_PER_TODO = 20
MAX_PER_PERSON = 200 * 1024 * 1024
MAX_LINKS = 50
LIMIT_TEXT = "4 MB"
PERSON_TEXT = "200 MB"

INLINE = ("image/png", "image/jpeg", "image/webp", "application/pdf")
ZIP_KINDS = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
}
OLE_KINDS = {".doc": "application/msword", ".xls": "application/vnd.ms-excel",
             ".ppt": "application/vnd.ms-powerpoint", ".msg": "application/vnd.ms-outlook"}
TEXT_KINDS = {".txt": "text/plain", ".md": "text/markdown", ".csv": "text/csv", ".tsv": "text/tab-separated-values",
              ".json": "application/json", ".log": "text/plain", ".xml": "text/xml", ".yaml": "text/yaml",
              ".yml": "text/yaml"}
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

REFUSED = "%s is %s, which is not kept here (images, PDF, Office, text, ZIP and links are)"


def _refused_kind(data):
    """A recognised kind that is refused -> its words, else None."""
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "a GIF"
    if data[4:8] == b"ftyp":
        return "a video or audio file"
    if data[:4] == b"RIFF" and data[8:12] in (b"WAVE", b"AVI "):
        return "a video or audio file"
    if data[:4] in (b"\x1aE\xdf\xa3", b"OggS", b"fLaC") or data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "a video or audio file"
    if data[:2] == b"MZ" or data[:4] in (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
        return "a program"
    return None


def kind(filename, data):
    ext = os.path.splitext((filename or "").lower())[1]
    data = bytes(data or b"")
    refused = _refused_kind(data)
    if refused:
        return None, REFUSED % (filename, refused)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", None
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", None
    if data[:5] == b"%PDF-":
        return "application/pdf", None
    if data[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return ZIP_KINDS.get(ext, "application/zip"), None
    if data[:8] == OLE:
        if ext in OLE_KINDS:
            return OLE_KINDS[ext], None
        return None, "%s is an old Office file without a .doc, .xls, .ppt or .msg name" % filename
    if data[:5] == b"{\\rtf":
        return "application/rtf", None
    if ext in TEXT_KINDS:
        if b"\x00" in data:
            return None, "%s has NUL bytes, so it is not a text file" % filename
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None, "%s is not UTF-8 text" % filename
        return TEXT_KINDS[ext] + "; charset=utf-8", None
    return None, ("%s is not a kind kept here: images (PNG, JPEG, WebP), PDF, Office, text, ZIP; add a link for "
                  "anything else" % filename)


def disposition(content_type, filename):
    """The Content-Disposition header: inline for images and PDFs, else a download under its name."""
    how = "inline" if content_type in INLINE else "attachment"
    ascii_name = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in filename) or "file"
    return '%s; filename="%s"; filename*=UTF-8\'\'%s' % (how, ascii_name, urllib.parse.quote(filename, safe=""))


def clean_url(url):
    """An http(s) link with a host -> the link, else None (no `javascript:`, no spaces, at most 2000 characters)."""
    url = (url or "").strip()
    if not url or len(url) > 2000 or any(c.isspace() or ord(c) < 32 for c in url):
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    return url


def host(url):
    return (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
