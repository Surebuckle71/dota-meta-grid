# Dota 2 Meta Hero Grid

A small one-window app that puts the current meta heroes from
[dota2protracker.com](https://dota2protracker.com/meta-hero-grids) into your
Dota 2 hero grid, so you see them during the draft.

![The app window](screenshot.png)

## Download (Windows)

1. Download `DotaMetaGrid.exe` from the [latest release](../../releases/latest).
2. Double-click it. Windows may show "Windows protected your PC" because the
   file isn't signed. Click **More info → Run anyway**.
3. Check the grid file path, pick your options, and click **Update Meta Grid**.
4. Restart Dota 2.

No Python needed for the .exe.

## What it does

- **Preview on launch.** Shows today's meta heroes per role before you
  install anything. Heroes that aren't in the grid you have installed get a
  green outline.
- **Hero picks.** Choose one of the site's three lists: *Most played*,
  *>50% winrate* or *D2PT rating*.
- **Grids to install.** The overview (one row per role) and/or the Carry,
  Mid, Offlane, Support and Hard Support grids.
- **Merge or replace.** Merge keeps your own grids and replaces all
  Dota2ProTracker grids with the ones you picked. Replace leaves only the
  meta grids.
- **Backups and undo.** Your current grid file is backed up before every
  update (the 10 newest backups are kept). *Undo last update* puts the
  previous one back.
- **Finds your grid file.** It looks for
  `Steam\userdata\<Steam ID>\570\remote\cfg\hero_grid_config.json`
  on its own. If your PC has several Steam accounts with Dota, pick yours with
  **Browse…**. Your choices are saved when you click Update (in
  `%APPDATA%\DotaMetaGrid\settings.json`, or `~/.config/DotaMetaGrid/` on
  macOS/Linux).

The grids update daily on the site, so open the app every few days or after a
patch and click Update. Your Dota grid only changes when you click Update.

## Run from source (Windows, macOS, Linux)

```
pip install -r requirements.txt
python meta_grid.pyw
```

On Linux you may also need `sudo apt install python3-tk`.

To build the .exe yourself on Windows, double-click `build_exe.bat`. The
result is `dist\DotaMetaGrid.exe`.

## How it works

The dota2protracker.com page includes its hero grids as data inside the page.
The app downloads the page, reads that data and writes it into Dota's
`hero_grid_config.json`. Hero names in the preview come from the
[OpenDota API](https://docs.opendota.com/).

If dota2protracker.com changes its page, the app will say it couldn't read the
page. Nothing is written to your grid file in that case.

This is a fan-made tool and isn't affiliated with Dota2ProTracker or Valve.

Made by surebuckle71. MIT License.
