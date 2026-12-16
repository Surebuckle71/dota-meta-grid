"""
Dota 2 Meta Hero Grid updater, by surebuckle71.

Double-click this file to open a small window. It shows a preview of today's
meta straight away (nothing is installed yet). The Update Meta Grid button:
  1. downloads the meta grids from dota2protracker.com (you pick the type:
     Most played, >50% winrate or D2PT rating, and which grids: the overview
     and/or the Carry, Mid, Offlane, Support and Hard Support grids),
  2. backs up your current hero_grid_config.json (timestamped copy),
  3. writes the new grid, either merged into your file or replacing it.

The file ends in .pyw instead of .py so Windows opens it without a black
console window. It is still an ordinary Python file.

To share it as one .exe (friends don't need Python), see build_exe.bat.

Sections, top to bottom:
  SETTINGS  - remembers your grid file path and merge/replace choice
  SCRAPING  - gets the grid data out of the dota2protracker.com page
  UPDATING  - backup + merge/replace + writing the file (no GUI code here)
  GUI       - the Tkinter window
"""

import glob
import json
import os
import re
import shutil
import threading
import time

import requests
from bs4 import BeautifulSoup
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox


# ============================================================ SETTINGS ====
# settings.json is stored in your user folder, not next to the program:
#   Windows:     %APPDATA%\DotaMetaGrid\settings.json
#   macOS/Linux: ~/.config/DotaMetaGrid/settings.json
# That way each person who runs the program gets their own settings, and it
# also works when the program is packaged as a single .exe. Contents e.g.
#   {"grid_file": "C:\\...\\hero_grid_config.json", "merge": true}

SETTINGS_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~/.config"),
                            "DotaMetaGrid")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}  # first run, or the file is broken: start fresh


def save_settings(settings):
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    tmp = SETTINGS_FILE + ".tmp"   # write a copy first, so a crash can't leave half a file
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)


def steam_userdata_dirs():
    """Places where Steam keeps per-account data."""
    dirs = [
        r"C:\Program Files (x86)\Steam\userdata",                     # Windows defaults
        r"C:\Program Files\Steam\userdata",
        os.path.expanduser("~/Library/Application Support/Steam/userdata"),  # macOS
        os.path.expanduser("~/.local/share/Steam/userdata"),           # Linux
        os.path.expanduser("~/.steam/steam/userdata"),
        os.path.expanduser("~/.var/app/com.valvesoftware.Steam/.local/share/Steam/userdata"),  # Flatpak
    ]
    try:  # Windows: Steam records its install folder (any drive) in the registry
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam_path = winreg.QueryValueEx(key, "SteamPath")[0]
        dirs.append(os.path.join(os.path.normpath(steam_path), "userdata"))
    except (ImportError, OSError):
        pass  # not Windows, or Steam not in the registry
    # drop duplicates, keep order
    seen, unique = set(), []
    for d in dirs:
        if os.path.normcase(d) not in seen:
            seen.add(os.path.normcase(d))
            unique.append(d)
    return unique


def guess_grid_file():
    """Find the hero_grid_config.json path for this PC, or "" if unsure.
    1. If exactly one Steam account already has a hero grid file, use it.
    2. Otherwise, if exactly one account has a Dota 2 config folder, use the
       (not yet existing) grid file path in it.
    With several accounts we can't know which is yours, so you pick (Browse)."""
    for tail in (["hero_grid_config.json"], []):
        found = {}  # lower-cased path -> path, so the same folder counts once
        for d in steam_userdata_dirs():
            # glob.escape: a "[" in the folder name would otherwise be read as a pattern
            pattern = os.path.join(glob.escape(d), "*", "570", "remote", "cfg", *tail)
            for p in glob.glob(pattern):
                if os.path.relpath(p, d).split(os.sep)[0] == "0":
                    continue  # userdata\0 is not a real Steam account
                # realpath: on Linux ~/.steam/steam is usually a link to
                # ~/.local/share/Steam, so the same folder must count once
                found.setdefault(os.path.normcase(os.path.realpath(p)), p)
        if len(found) == 1:
            path = found.popitem()[1]
            return path if tail else os.path.join(path, "hero_grid_config.json")
        if len(found) > 1:
            return ""
    return ""


# ============================================================ SCRAPING ====
# How the site works: /meta-hero-grids is a SvelteKit page. The server embeds
# the grid data in a <script> tag as a JavaScript object:
#   grids:{matches:{...}, matches_wr:{...}, d2ptrating:{...}}
# Each of those is already in Dota's hero_grid_config.json format (hero_ids,
# positions, sizes). The site's Download button just saves that object, so we
# read the same object here.

PAGE_URL = "https://dota2protracker.com/meta-hero-grids"
HEROES_URL = "https://api.opendota.com/api/heroes"  # only for showing names

# The three grid types the site offers (its three Download buttons).
# key in the page data -> (button label, description from the site)
GRID_MODES = {
    "matches": ("Most played",
                "Top 7 most picked heroes per role in high-MMR pub matches this patch."),
    "matches_wr": (">50% winrate",
                   "Most played heroes per role, counting only heroes above 50% winrate."),
    "d2ptrating": ("D2PT rating",
                   "Top heroes per role ranked by Dota2ProTracker's own rating system."),
}
DEFAULT_GRID_MODE = "matches_wr"

# Every grid the site makes is named "Dota2ProTracker <patch> - ...".
# In merge mode, all configs starting with this are treated as ours and
# replaced; everything else in your file is left alone.
SITE_PREFIX = "Dota2ProTracker"

# The site sits behind Cloudflare. A bare request gets a 403 "Just a moment..."
# page; a normal browser User-Agent gets the real page.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/128.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


class FetchError(Exception):
    """Network problem: no connection, timeout, blocked, etc."""


class ParseError(Exception):
    """We got the page, but it no longer looks the way we expect."""


def fetch_page():
    try:
        resp = requests.get(PAGE_URL, headers=HEADERS, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as e:
        raise FetchError(str(e)) from e
    return resp.text


def _cut_object(text, start):
    """Return the {...} block starting at text[start], matching braces.
    Braces inside "strings" are ignored."""
    depth, in_str, i = 0, False, start
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1              # skip the escaped character
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
        i += 1
    raise ParseError("unbalanced braces in grid data")


def _js_to_json(js):
    """The embedded data is a JavaScript object, which looks like JSON except
    keys have no quotes (grids:{...} instead of "grids":{...}). Add the quotes
    so Python's json module can read it. Also turn the short forms JavaScript
    tools write for some values into JSON: !0 -> true, !1 -> false,
    void 0 / undefined -> null."""
    out, i, in_str = [], 0, False
    key = re.compile(r"([A-Za-z_$][\w$]*)\s*:")
    literals = [("void 0", "null"), ("undefined", "null"), ("!0", "true"), ("!1", "false")]
    while i < len(js):
        c = js[i]
        if in_str:
            out.append(c)
            if c == "\\":
                out.append(js[i + 1])
                i += 1
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        m = key.match(js, i)
        # a key comes right after { or , (spaces in between are allowed)
        before = next((ch for part in reversed(out) for ch in reversed(part)
                       if not ch.isspace()), "") if m else ""
        if m and before and before in "{,":
            out.append('"%s":' % m.group(1))
            i = m.end()
            continue
        lit = next(((js_word, json_word) for js_word, json_word in literals
                    if js.startswith(js_word, i)
                    and not re.match(r"[\w$]", js[i + len(js_word):i + len(js_word) + 1])), None)
        if lit:
            out.append(lit[1])
            i += len(lit[0])
            continue
        out.append(c)
        i += 1
    return "".join(out)


def parse_grids(html):
    """Return {mode: {"version": 3, "configs": [...]}} from the page HTML."""
    soup = BeautifulSoup(html, "html.parser")
    script = next((s.string for s in soup.find_all("script")
                   if s.string and "grids:{" in s.string), None)
    if script is None:
        raise ParseError("no <script> containing 'grids:{' found")
    js = _cut_object(script, script.index("grids:{") + len("grids:"))
    try:
        return json.loads(_js_to_json(js))
    except json.JSONDecodeError as e:
        raise ParseError(f"grid data is not valid JSON after conversion: {e}") from e


# Each grid type has 6 grids. The site names them "Dota2ProTracker <patch> - <part>".
# part on the site -> label in our window
GRID_PARTS = {
    "All Roles": "Overview",       # 5 role rows + All Heroes
    "Carry": "Carry",              # top heroes for the role, plus best/worst
    "Mid": "Mid",                  # teammates and opponents for each of them
    "Offlane": "Offlane",
    "Support": "Support",
    "Hard Support": "Hard Support",
}


def download_grids():
    """Fetch the page once and return all grids of all types."""
    return parse_grids(fetch_page())


def config_name(config):
    """The name of one grid config, or "" if it has none (or isn't a config)."""
    if not isinstance(config, dict):
        return ""
    return str(config.get("config_name") or "")


def pick_configs(grids, mode, parts):
    """From downloaded grids, return the configs for one grid type and the
    chosen parts, in the site's order. mode="matches_wr", parts=["All Roles"]
    gives [{"config_name": "Dota2ProTracker 7.41f - All Roles (>50% winrate)", ...}]."""
    picked = []
    configs = (grids.get(mode) or {}).get("configs") if isinstance(grids, dict) else None
    if not isinstance(configs, list):
        raise ParseError(f"no grid list found under '{mode}'")
    for part in GRID_PARTS:
        if part not in parts:
            continue
        cfg = next((c for c in configs
                    if config_name(c).endswith(" - " + part)), None)
        if cfg is None or not cfg.get("categories"):
            raise ParseError(f"no '{part}' grid found under '{mode}'")
        # All three grid types have the same names on the site. Add the type,
        # so you can tell in Dota's grid dropdown which one you have.
        # (dict(...) makes a copy, so the downloaded data stays unchanged.)
        picked.append(dict(cfg, config_name=f"{cfg['config_name']} ({GRID_MODES[mode][0]})"))
    return picked


# ============================================================ UPDATING ====

# Backups made by this program look like hero_grid_config_backup_20260926-204147.json.
# Only files with exactly this pattern are ever deleted or restored. Other
# files, like a hand-made hero_grid_config_backup.json, are never touched.
BACKUP_PATTERN = re.compile(r"hero_grid_config_backup_\d{8}-\d{6}(_\d+)?\.json")
KEEP_BACKUPS = 10


def list_backups(folder):
    """This program's backups in `folder`, oldest first. Sorted by the
    date-time in the name, then by the _2, _3, ... number (as a number, so
    _10 comes after _9)."""
    def order(name):
        stamp = re.search(r"\d{8}-\d{6}", name).group()
        extra = re.search(r"_(\d+)\.json$", name)
        return stamp, int(extra.group(1)) if extra else 1
    try:
        return sorted((n for n in os.listdir(folder) if BACKUP_PATTERN.fullmatch(n)), key=order)
    except OSError:
        return []


def prune_backups(folder):
    """Delete all but the newest KEEP_BACKUPS backups."""
    for name in list_backups(folder)[:-KEEP_BACKUPS]:
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass  # e.g. file in use; try again next time


def backup_time(name):
    """'hero_grid_config_backup_20260926-204147.json' -> '26 Sep 2026, 20:41'"""
    stamp = re.search(r"\d{8}-\d{6}", name).group()
    return time.strftime("%d %b %Y, %H:%M", time.strptime(stamp, "%Y%m%d-%H%M%S"))


def undo_last_update(grid_file):
    """Put the newest backup back in place of hero_grid_config.json.
    The file it replaces is kept as hero_grid_config_before_undo.json
    (overwritten by the next Undo). The backup is used up, so pressing
    Undo again goes one more step back. Returns a success message."""
    folder = os.path.dirname(grid_file)
    backups = list_backups(folder)
    if not backups:
        raise ValueError("No backups to restore yet. One is made each time you "
                         "click Update Meta Grid.")
    newest = backups[-1]
    msg = f"Undone. Restored the backup from {backup_time(newest)}.\n"
    if os.path.isfile(grid_file):
        shutil.copy2(grid_file, os.path.join(folder, "hero_grid_config_before_undo.json"))
        msg += "The replaced file was kept as hero_grid_config_before_undo.json.\n"
    os.replace(os.path.join(folder, newest), grid_file)
    return msg + "Restart Dota 2 to see it."


def installed_overview(grid_file):
    """The Dota2ProTracker overview grid that is in your grid file right now,
    or None. Used to mark which heroes in the preview are new."""
    try:
        with open(grid_file, encoding="utf-8-sig") as f:
            configs = json.load(f).get("configs", [])
        return next((c for c in configs
                     if config_name(c).startswith(SITE_PREFIX)
                     and " - All Roles" in config_name(c)), None)
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def backup(grid_file):
    """Copy the current file to hero_grid_config_backup_<date-time>.json in
    the same folder. A new name each time, so no old backup is overwritten.
    Returns the backup file name."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = os.path.dirname(grid_file)
    name = f"hero_grid_config_backup_{stamp}.json"
    n = 2
    while os.path.exists(os.path.join(folder, name)):  # two clicks in one second
        name = f"hero_grid_config_backup_{stamp}_{n}.json"
        n += 1
    shutil.copy2(grid_file, os.path.join(folder, name))
    return name


def update_grid(grid_file, merge, mode=DEFAULT_GRID_MODE, parts=("All Roles",)):
    """Do the whole update. Returns (success message, all downloaded grids).
    Raises FetchError / ParseError / ValueError / OSError on problems.
    Nothing on disk is touched until the new grid has been downloaded and,
    in merge mode, your current file has been read successfully."""
    folder = os.path.dirname(grid_file)
    if not os.path.isdir(folder):
        raise ValueError(f"Folder not found:\n{folder}\n"
                         "Check the Steam ID in the path (Browse... to pick it).")

    if not parts:
        raise ValueError("Pick at least one grid to install.")
    grids = download_grids()
    new_configs = pick_configs(grids, mode, parts)
    exists = os.path.isfile(grid_file)

    if merge and exists:
        # utf-8-sig: also reads files that some editors save with a "BOM" mark
        with open(grid_file, encoding="utf-8-sig") as f:
            try:
                data = json.load(f)
            except ValueError:
                data = None
        if not isinstance(data, dict) or not isinstance(data.get("configs", []), list):
            raise ValueError("Your current hero_grid_config.json isn't a hero grid file "
                             "this program can read, so it can't be merged. Nothing was changed.\n"
                             "Choose 'Replace' instead (it still makes a backup).")
        # keep every config that isn't from dota2protracker, put the new ones first
        kept = [c for c in data.get("configs", [])
                if not config_name(c).startswith(SITE_PREFIX)]
        data["configs"] = new_configs + kept
        data.setdefault("version", 3)
    else:
        data = {"version": 3, "configs": new_configs}

    backup_name = backup(grid_file) if exists else None
    prune_backups(folder)

    # Write to a temporary file first, then swap it in. If something fails
    # halfway, your real file is never left half-written.
    tmp = grid_file + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, grid_file)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)   # don't leave the half-written copy lying around
        raise

    how = "merged" if merge else "replaced"
    if len(new_configs) == 1:
        msg = f"Updated! Installed \"{new_configs[0]['config_name']}\" ({how})."
    else:
        msg = f"Updated! Installed {len(new_configs)} grids ({GRID_MODES[mode][0]}, {how})."
    if backup_name:
        msg += f"\nBackup: {backup_name}"
    return msg + "\nRestart Dota 2 to see it.", grids


def hero_names():
    """{hero_id: "Anti-Mage", ...} from OpenDota, for showing names in the
    window. The grid file itself only needs the ids, so if this fails we
    just show "#id" instead."""
    try:
        data = requests.get(HEROES_URL, timeout=10).json()
        return {h["id"]: h["localized_name"] for h in data}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return {}


# ================================================================= GUI ====

# Colors borrowed from Dota's own client: dark slate panels with gold trim,
# Radiant green for success and Dire red for errors.
BG = "#15191E"        # window background
PANEL = "#1F252C"     # hero chips, input box, buttons
LINE = "#313A44"      # thin divider lines, hover
GOLD = "#C8A15A"      # main button, #1 hero in each role
GOLD_HI = "#DDB872"   # main button on hover
GOLD_DIM = "#4A3D22"  # selected toggle button
TEXT = "#E6DDCB"
MUTED = "#8A8F96"
RADIANT = "#6DB365"
DIRE = "#D0605A"

PAD = 22              # space around the window edges

MODE_HINTS = {
    True: "Keeps your other grids. Old Dota2ProTracker grids are swapped for the new ones.",
    False: "The file will hold only the meta grids you picked.",
}
PARTS_HINT = ("Overview: one row per role. Role grids: that role's top heroes, "
              "plus the best and worst teammates and opponents for each.")


def error_text(e):
    """Turn a problem into the message shown in the window."""
    if isinstance(e, FetchError):
        return f"Failed to fetch - check your connection.\n({e})"
    if isinstance(e, ParseError):
        return f"Couldn't parse the page - dota2protracker.com may have changed its layout.\n({e})"
    if isinstance(e, ValueError):
        return str(e)
    return f"Couldn't read/write the grid file:\n{e}"


def pick_font(*names):
    """First font from the list that is installed, so the window still
    works on a PC without Bahnschrift (e.g. macOS/Linux)."""
    available = set(tkfont.families())
    return next((n for n in names if n in available), "TkDefaultFont")


def dark_title_bar(root):
    """Ask Windows 10/11 for a dark title bar. Harmless no-op elsewhere."""
    try:
        import ctypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
    except Exception:
        pass


def flat_button(parent, text, command, font, bg, fg, hover, **kw):
    """A flat button that changes color when the mouse is over it."""
    b = tk.Button(parent, text=text, command=command, font=font, bg=bg, fg=fg,
                  activebackground=hover, activeforeground=fg, relief="flat", bd=0,
                  cursor="hand2", highlightthickness=1, highlightbackground=BG,
                  highlightcolor=GOLD, **kw)
    b.bind("<Enter>", lambda e: b["state"] != "disabled" and b.config(bg=hover))
    b.bind("<Leave>", lambda e: b.config(bg=bg))
    return b


def toggle_row(parent, variable, options, font, on_change):
    """A row of buttons where exactly one is selected (like tabs).
    These are Radiobuttons with the round dot turned off; the selected one
    gets a gold tint. options = [(label, value), ...]."""
    row = tk.Frame(parent, bg=BG)
    for text, value in options:
        tk.Radiobutton(row, text=text, variable=variable, value=value, indicatoron=False,
                       command=on_change, font=font, bg=PANEL, fg=TEXT, selectcolor=GOLD_DIM,
                       activebackground=LINE, activeforeground=TEXT, relief="flat", bd=0,
                       offrelief="flat", width=12, pady=5, cursor="hand2",
                       highlightthickness=1, highlightbackground=BG,
                       highlightcolor=GOLD).pack(side="left", padx=(0, 2))
    return row


def check_row(parent, options, font):
    """Like toggle_row, but any number of buttons can be selected.
    options = [(label, BooleanVar), ...]."""
    row = tk.Frame(parent, bg=BG)
    for text, var in options:
        tk.Checkbutton(row, text=text, variable=var, indicatoron=False,
                       font=font, bg=PANEL, fg=TEXT, selectcolor=GOLD_DIM,
                       activebackground=LINE, activeforeground=TEXT, relief="flat", bd=0,
                       offrelief="flat", width=12, pady=5, cursor="hand2",
                       highlightthickness=1, highlightbackground=BG,
                       highlightcolor=GOLD).pack(side="left", padx=(0, 2))
    return row


def main():
    settings = load_settings()
    names = {}   # hero id -> name, filled after the first download
    latest = {}  # {"grids": ...} = the most recently downloaded grids

    root = tk.Tk()
    root.title("Dota 2 Meta Grid")
    root.configure(bg=BG)
    root.resizable(False, False)
    root.minsize(760, 0)   # wide enough for the board, so the window doesn't jump
    dark_title_bar(root)

    display = pick_font("Bahnschrift SemiBold Condensed", "Bahnschrift", "Segoe UI Semibold")
    body = pick_font("Segoe UI", "Helvetica")
    mono = pick_font("Consolas", "Menlo", "Courier")

    grid_mode = settings.get("grid_mode")
    if grid_mode not in GRID_MODES:
        grid_mode = DEFAULT_GRID_MODE
    mode_var = tk.StringVar(value=grid_mode)

    # --- header: title on the left, patch + grid type on the right ---
    header = tk.Frame(root, bg=BG)
    header.pack(fill="x", padx=PAD, pady=(PAD, 6))
    tk.Label(header, text="META HERO GRID", font=(display, 22), bg=BG, fg=TEXT).pack(side="left")
    tk.Label(header, text="by surebuckle71", font=(body, 9), bg=BG,
             fg=GOLD).pack(side="left", anchor="s", padx=(10, 0), pady=(0, 5))
    patch_label = tk.Label(header, text=f"dota2protracker  ·  {GRID_MODES[grid_mode][0]}",
                           font=(body, 9), bg=BG, fg=MUTED)
    patch_label.pack(side="right", anchor="s", pady=(0, 5))
    tk.Frame(root, bg=GOLD, height=2).pack(fill="x", padx=PAD)

    # --- the board: one row per role, like the in-game grid ---
    board = tk.Frame(root, bg=BG)
    board.pack(fill="x", padx=PAD, pady=(14, 16))

    def current_overview():
        """Overview grid of the selected type from the latest download, or None."""
        try:
            return pick_configs(latest["grids"], mode_var.get(), ["All Roles"])[0]
        except (KeyError, ParseError):
            return None

    def refresh_header():
        label = GRID_MODES[mode_var.get()][0]
        config = current_overview()
        if config is None:
            patch_label.config(text=f"dota2protracker  ·  {label}")
        else:
            patch = config["config_name"].replace(SITE_PREFIX, "").split(" - ")[0].strip()
            patch_label.config(text=f"Patch {patch}  ·  {label}")

    def draw_board(message="Couldn't load a preview."):
        """Show the overview of the selected type, or `message` if there is
        nothing to show yet."""
        for w in board.winfo_children():
            w.destroy()
        config = current_overview()
        if config is None:
            tk.Label(board, text=message, font=(body, 10), bg=BG, fg=MUTED,
                     justify="left").pack(anchor="w", pady=30)
            return
        # Compare with the overview that is in the grid file right now:
        # {"Carry": {48, 12, ...}, ...}
        installed = installed_overview(path_var.get().strip())
        try:
            installed_ids = ({c["category_name"]: set(c["hero_ids"]) for c in installed["categories"]}
                             if installed else {})
        except (KeyError, TypeError):   # odd file: just don't compare
            installed, installed_ids = None, {}
        changes = 0
        for cat in config["categories"]:
            if cat["category_name"] == "All Heroes":
                continue
            row = tk.Frame(board, bg=BG)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=cat["category_name"].upper(), font=(display, 11), bg=BG,
                     fg=MUTED, width=14, anchor="w").pack(side="left")
            for rank, hero_id in enumerate(cat["hero_ids"]):
                is_new = installed is not None and hero_id not in installed_ids.get(cat["category_name"], set())
                changes += is_new
                # every chip has a 1px border: green if new, else the chip's own color
                tk.Label(row, text=names.get(hero_id, f"#{hero_id}"), font=(body, 9),
                         bg=PANEL, fg=GOLD if rank == 0 else TEXT,   # #1 pick in gold
                         highlightthickness=1,
                         highlightbackground=RADIANT if is_new else PANEL,
                         padx=8, pady=3).pack(side="left", padx=(0, 4))
        if installed is None:
            legend, color = "No installed overview grid to compare with.", MUTED
        elif changes:
            legend = (f"Green outline: not in the grid you have installed "
                      f"({changes} hero{'es' if changes > 1 else ''}).")
            color = RADIANT
        else:
            legend, color = "Same heroes as the grid you have installed.", MUTED
        tk.Label(board, text=legend, font=(body, 9), bg=BG, fg=color).pack(anchor="w", pady=(6, 0))

    draw_board("Loading today's meta…")
    tk.Frame(root, bg=LINE, height=1).pack(fill="x", padx=PAD)

    # --- settings: grid file + merge/replace ---
    form = tk.Frame(root, bg=BG)
    form.pack(fill="x", padx=PAD, pady=(14, 0))

    tk.Label(form, text="GRID FILE", font=(display, 10), bg=BG, fg=MUTED).pack(anchor="w")
    path_row = tk.Frame(form, bg=BG)
    path_row.pack(fill="x", pady=(3, 12))
    path_var = tk.StringVar(value=settings.get("grid_file") or guess_grid_file())
    # The Entry sits in a frame so the text gets some space from the border.
    box = tk.Frame(path_row, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
    box.pack(side="left", fill="x", expand=True)
    tk.Entry(box, textvariable=path_var, font=(mono, 9), bg=PANEL, fg=TEXT,
             insertbackground=TEXT, relief="flat", bd=0,
             highlightthickness=0).pack(fill="x", padx=8, ipady=6)

    def browse():
        start = os.path.dirname(path_var.get()) or os.path.expanduser("~")
        chosen = filedialog.asksaveasfilename(
            title="Pick hero_grid_config.json (in Steam\\userdata\\<id>\\570\\remote\\cfg)",
            initialdir=start, initialfile="hero_grid_config.json",
            filetypes=[("JSON", "*.json")], confirmoverwrite=False)
        if chosen:
            path_var.set(os.path.normpath(chosen))
            if "grids" in latest:   # compare the preview with the newly picked file
                draw_board()

    flat_button(path_row, "Browse…", browse, (body, 9), PANEL, TEXT, LINE,
                padx=12).pack(side="left", padx=(6, 0), fill="y")

    # --- which of the site's three grid types to download ---
    tk.Label(form, text="HERO PICKS", font=(display, 10), bg=BG, fg=MUTED).pack(anchor="w")
    mode_hint = tk.Label(form, text=GRID_MODES[grid_mode][1], font=(body, 9), bg=BG, fg=MUTED)

    def mode_changed():
        mode_hint.config(text=GRID_MODES[mode_var.get()][1])
        refresh_header()
        if "grids" in latest:   # switch the board to the newly picked type
            draw_board()

    toggle_row(form, mode_var, [(label, key) for key, (label, _) in GRID_MODES.items()],
               (body, 9), mode_changed).pack(anchor="w", pady=(3, 0))
    mode_hint.pack(anchor="w", pady=(4, 12))

    # --- which grids to install (any combination) ---
    tk.Label(form, text="GRIDS TO INSTALL", font=(display, 10), bg=BG, fg=MUTED).pack(anchor="w")
    saved_parts = settings.get("parts")
    if not isinstance(saved_parts, list):
        saved_parts = ["All Roles"]
    part_vars = {part: tk.BooleanVar(value=part in saved_parts) for part in GRID_PARTS}
    check_row(form, [(GRID_PARTS[p], v) for p, v in part_vars.items()],
              (body, 9)).pack(anchor="w", pady=(3, 0))
    tk.Label(form, text=PARTS_HINT, font=(body, 9), bg=BG, fg=MUTED).pack(anchor="w", pady=(4, 12))

    # --- merge or replace ---
    tk.Label(form, text="WHEN UPDATING", font=(display, 10), bg=BG, fg=MUTED).pack(anchor="w")
    merge_var = tk.BooleanVar(value=settings.get("merge", True))
    hint = tk.Label(form, text=MODE_HINTS[merge_var.get()], font=(body, 9), bg=BG, fg=MUTED)
    toggle_row(form, merge_var, [("Merge", True), ("Replace", False)], (body, 9),
               lambda: hint.config(text=MODE_HINTS[merge_var.get()])).pack(anchor="w", pady=(3, 0))
    hint.pack(anchor="w", pady=(4, 0))

    # --- the main button + status message ---
    status = tk.Label(root, text="", font=(body, 9), bg=BG, fg=MUTED,
                      justify="left", anchor="w", wraplength=700)

    def show(text, color):
        status.config(text=text, fg=color)
        root.update_idletasks()   # redraw now, before the slow download starts

    # The update downloads the page, which can take a while. Like the preview
    # below, it runs in a background thread so the window doesn't freeze.
    # The thread puts its results in update_result, and check_update (run by
    # the window every 100 ms) shows them.
    update_result = {}

    def run_update(grid_file, merge, mode, parts):
        # background thread: no Tkinter calls in here
        try:
            update_result["msg"], update_result["grids"] = update_grid(grid_file, merge, mode, parts)
            if not names:
                update_result["names"] = hero_names()
        except (FetchError, ParseError, ValueError, OSError) as e:
            update_result["error"] = e

    def check_update(thread):
        if thread.is_alive():
            root.after(100, check_update, thread)
            return
        button.config(state="normal", text="UPDATE META GRID")
        undo_button.config(state="normal")
        if "error" in update_result:
            show(error_text(update_result["error"]), DIRE)
            return
        latest["grids"] = update_result["grids"]
        names.update(update_result.get("names", {}))
        draw_board()
        refresh_header()
        show(update_result["msg"], RADIANT)

    def on_click():
        if button["state"] == "disabled":   # an update is already running
            return
        grid_file = path_var.get().strip()
        if not grid_file:
            show("Pick your hero_grid_config.json first (Browse…).", DIRE)
            return
        mode = mode_var.get()
        parts = [p for p, v in part_vars.items() if v.get()]
        try:
            save_settings({"grid_file": grid_file, "merge": merge_var.get(),
                           "grid_mode": mode, "parts": parts})
        except OSError:
            pass   # settings are only a convenience; still do the update
        button.config(state="disabled", text="UPDATING…")
        undo_button.config(state="disabled")   # no Undo while the file is being written
        show("Downloading today's meta from dota2protracker.com…", MUTED)
        update_result.clear()
        thread = threading.Thread(target=run_update, daemon=True,
                                  args=(grid_file, merge_var.get(), mode, parts))
        thread.start()
        root.after(100, check_update, thread)

    def on_undo():
        grid_file = path_var.get().strip()
        backups = list_backups(os.path.dirname(grid_file)) if grid_file else []
        if not backups:
            show("No backups to restore yet. One is made each time you click Update Meta Grid.", DIRE)
            return
        if not messagebox.askyesno(
                "Undo last update",
                f"Restore the backup from {backup_time(backups[-1])}?\n\n"
                "Your current grid file will be kept as hero_grid_config_before_undo.json.",
                parent=root):
            return
        try:
            show(undo_last_update(grid_file), RADIANT)
        except (ValueError, OSError) as e:
            show(error_text(e), DIRE)
        if "grids" in latest:   # update the green "new hero" outlines
            draw_board()

    # main button and the smaller Undo button side by side
    actions = tk.Frame(root, bg=BG)
    actions.pack(fill="x", padx=PAD, pady=(18, 10))
    button = flat_button(actions, "UPDATE META GRID", on_click, (display, 14), GOLD, BG, GOLD_HI,
                         disabledforeground="#6B5A36", pady=10)
    button.pack(side="left", fill="x", expand=True)
    undo_button = flat_button(actions, "Undo last update", on_undo, (body, 9), PANEL, TEXT, LINE,
                              padx=14)
    undo_button.pack(side="left", fill="y", padx=(6, 0))
    status.pack(fill="x", padx=PAD, pady=(0, PAD))
    root.bind("<Return>", lambda e: on_click())

    # --- preview on launch ---
    # Downloading takes a second or two. Doing it in a background thread lets
    # the window appear right away. Tkinter may only be used from the main
    # thread, so the background thread just stores its results, and
    # check_preview (run by the window every 100 ms) displays them.
    result = {}

    def load_preview():
        try:
            result["grids"] = download_grids()
            result["names"] = hero_names()
        except (FetchError, ParseError) as e:
            result["error"] = e
        except Exception as e:   # anything else: show it instead of hanging on "Loading…"
            result["error"] = ParseError(repr(e))

    def check_preview():
        if worker.is_alive():
            root.after(100, check_preview)
            return
        names.update(result.get("names", {}))
        if "grids" in latest:
            draw_board()   # an Update finished first; just refresh the names
            return
        # Only change the status if nothing else (e.g. an Update) has used it since.
        untouched = status["text"].startswith("Loading today's meta")
        if "error" in result:
            draw_board("Couldn't load a preview.")
            if untouched:
                show(error_text(result["error"]), DIRE)
            return
        latest["grids"] = result["grids"]
        draw_board()
        refresh_header()
        if untouched:
            show("Preview of today's meta. Nothing is installed until you click Update Meta Grid.", MUTED)

    worker = threading.Thread(target=load_preview, daemon=True)
    worker.start()
    show("Loading today's meta from dota2protracker.com…", MUTED)
    root.after(100, check_preview)

    root.mainloop()


if __name__ == "__main__":
    main()
