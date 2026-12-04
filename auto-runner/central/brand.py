"""The service's logo: browser tab icon, home-screen icon and the icon MCP clients show next to the connector.

The files live in `static/brand/`: `icon.png` (512x512), `apple-touch-icon.png` (180x180), `favicon.ico` (16, 32 and
48 px) and `icon.svg`. They are served at the site root too (`/favicon.ico`, `/apple-touch-icon.png`, `/icon.png`,
`/icon.svg`), where browsers and favicon services look for them, and `initialize` names `icon.png` and `icon.svg` in
`serverInfo.icons` (the MCP 2025-11-25 field; older clients ignore it). A client such as claude.ai may cache the
icon it saw first.

To use your own logo: `python -m central brand --logo path/to/logo.png` (a square PNG, 512 px or larger; needs
Pillow, `pip install pillow`, on the computer that runs it, not on the server) writes the three raster files, then
commit them. Replace `icon.svg` by hand with your vector logo, or delete it and the PNG is used alone.
"""
import os

from flask import Blueprint, abort, current_app, send_from_directory

bp = Blueprint("brand", __name__)

FILES = {"favicon.ico": "image/x-icon", "apple-touch-icon.png": "image/png", "icon.png": "image/png",
         "icon.svg": "image/svg+xml"}
CACHE_SECONDS = 86400


def folder():
    return os.path.join(current_app.static_folder, "brand")


def present(name):
    return os.path.isfile(os.path.join(folder(), name))


@bp.get("/favicon.ico", defaults={"name": "favicon.ico"})
@bp.get("/apple-touch-icon.png", defaults={"name": "apple-touch-icon.png"})
@bp.get("/icon.png", defaults={"name": "icon.png"})
@bp.get("/icon.svg", defaults={"name": "icon.svg"})
def icon(name):
    if not present(name):
        abort(404)
    return send_from_directory(folder(), name, mimetype=FILES[name], max_age=CACHE_SECONDS)


def server_icons(base):
    """-> the `icons` list for MCP `serverInfo` (absolute URLs), only for files that exist."""
    out = []
    if present("icon.png"):
        out.append({"src": base + "/icon.png", "mimeType": "image/png", "sizes": ["512x512"]})
    if present("icon.svg"):
        out.append({"src": base + "/icon.svg", "mimeType": "image/svg+xml", "sizes": ["any"]})
    return out


def make_icons(logo_path, out_dir):
    """Write icon.png, apple-touch-icon.png and favicon.ico in `out_dir` from a square logo image."""
    from PIL import Image                                   # a tool for the person updating the logo, not the server
    image = Image.open(logo_path).convert("RGBA")
    side = min(image.size)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    image = image.crop((left, top, left + side, top + side))
    image.resize((512, 512), Image.LANCZOS).save(os.path.join(out_dir, "icon.png"))
    image.resize((180, 180), Image.LANCZOS).save(os.path.join(out_dir, "apple-touch-icon.png"))
    image.resize((48, 48), Image.LANCZOS).save(os.path.join(out_dir, "favicon.ico"), sizes=[(16, 16), (32, 32), (48, 48)])
    return ["icon.png", "apple-touch-icon.png", "favicon.ico"]
