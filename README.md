# SC Profile Manager

A small Windows tool for Star Citizen control profiles, built for a VKB
Gladiator NXT setup (right stick + left stick with THQ module).

* **Backup & restore**: copies your exported profiles
  (`controls\mappings\layout_*.xml`), the live `actionmaps.xml` and
  `attributes.xml` to `Documents\SC Profile Manager\Backups\<LIVE|PTU>`,
  outside the USER folder. One click puts them back after a USER wipe.
  A backup is also taken automatically at start-up whenever your files changed.
* **Edit bindings**: every control grouped by what it does (Turning, Moving, Speed ...),
  with the versions of one setting (axis, hold, tap ...) folded into one row and an
  (i) button that explains each. Bindings show as coloured chips per stick (keyboard,
  mouse, js1..jsN); a Game order switch shows the game's own lists. Change, unbind or
  reset them, then save. Saving is refused while
  `StarCitizen.exe` runs, and the old file is always copied aside first.
* **Device order safety**: lists controllers in Windows (DirectInput) order
  with axis/button/hat counts, so the two identically named
  "VKBsim Gladiator NXT L THQ" entries can be told apart. Give each device a
  role once, tag which role each jsN slot in a profile was made for, and
  "Check order & fix profile" renumbers the slots if Windows reordered them.
* **Live button lights**: press a stick button and every binding that uses
  it lights green in the Bindings list (with a "Last pressed: js2 button22"
  readout). Tick *Show only what the pressed button does* to filter the list
  to that button. The **Controller test** tab shows all 128 buttons, the 8
  axes and the hat of each device, like VKBDevCfg's Test tab, plus what the
  held buttons do in your profile. In the edit dialog, *Detect* binds whatever
  you press next.
* **Patch check**: after a game update, reads `defaultProfile.xml` from
  `Data.p4k`, keeps a snapshot per build and reports new, removed and renamed
  actions, changed default keys, and which of *your* bindings now point at
  actions that no longer exist. Renamed actions can be moved over in one click.

## Run it

1. Install Python 3.12 or newer from <https://www.python.org/downloads/>
   (tick **Add python.exe to PATH**).
2. Download this repository (Code > Download ZIP) and unzip it anywhere.
3. Double-click **`run.bat`**. The first start installs the window component
   (`pywebview`, which shows the app with the Edge engine built into Windows).
   If that can't be installed, the app opens its classic window instead;
   `run.bat --classic` always opens the classic window.
4. If your game isn't in `C:\Program Files\Roberts Space Industries\StarCitizen`,
   set the folder on the **Settings** tab (the folder that contains `LIVE`).

Prefer a single .exe? Run `build_exe.bat`, or download the
`SCProfileManager-exe` artifact from the repository's Actions tab.

## The window

The app is a dark "cockpit" style window with a menu on the left: Bindings,
Backups, Devices, VKB sticks, Stick tuning, Controller test, Patch check and
Settings, plus Help. The game channel (LIVE, PTU...) is picked at the top of
the menu and the game's running state is shown at the bottom.

The screens are plain HTML/CSS/JS in `scpm/web`, talking to Python through
`scpm/webapi.py`. To work on them in a normal browser without sticks:
`py -m scpm.webdev --demo`, then open <http://127.0.0.1:8765/?dev>.

## Typical use

**Before anything else**: Backups tab > *Back up now*.

**After a USER folder wipe**: start the tool (game closed) > Backups >
pick the newest backup > *Restore selected* > start the game.

**Moving to PTU / Hotfix (or back)**: switch channel at the top left. When
another channel has controls, the Bindings page shows *Copy from LIVE…* (and
highlights it when the other channel's bindings are newer). The dialog shows
both sides first: game version, when each game was updated, when each one's
bindings last changed. Pick the files to copy; a copy that would replace a
newer one is unticked. Bindings are checked against the actions the target's
game version has (*Check PTU's game files* reads its Data.p4k), and bindings
on renamed actions can be moved to the new names while copying. Graphics
settings are merged value by value into the target's own `attributes.xml`,
never copied whole. Everything replaced in the target is copied aside first
(Backups > Show safety copies). The source channel is never changed.

**Changing a binding**: Bindings tab > pick `actionmaps.xml (active in game)`
to change what the game loads at launch, or an exported `layout_*.xml` and then
load it in game via *Options > Keybindings > Control Profiles*. Double-click a
row, type the input (`button5`, `x`, `rotz`, `lalt+f`), OK, *Save changes*.
Tick *Show unbound game actions* to bind something you haven't bound yet
(needs one patch-check snapshot).

**Device order**: Devices tab > select each controller and assign a role
(Right stick / Left stick / THQ). Not sure which "L THQ" entry is which?
Open `joy.cpl`, press a button and see which one reacts; the stick and the
THQ module report different axis/button counts. Then, under step 2, say which
role each jsN slot of your profile is for and press *Save slot roles*. From
then on *Check order & fix profile* (or `run.bat fix-order actionmaps --yes`
before launching) fixes swapped sticks.

> The js numbers shown are *predicted* from Windows' DirectInput order, which
> is what games normally follow. After the first launch, compare with
> in-game Keybindings once to confirm it matches on your PC.

**Patch check**: runs by itself when the game build changes. If it cannot read
`Data.p4k` directly, either `py -m pip install zstandard`, or set
`unp4k.exe` on the Settings tab, or extract
`Data\Libs\Config\defaultProfile.xml` yourself and use
*Use an extracted defaultProfile.xml*. The first run only stores a snapshot;
the comparison starts with the next patch.

**Finding a button**: open the profile on the Bindings tab, then just press
buttons on the sticks. The row(s) using that button turn green and the list
jumps to them. To go the other way (you see `button22` in a row and want to
know which physical button it is), press buttons until that row lights up.
Slot numbers follow the game's own `actionmaps.xml`, so js1/js2/js3 match
what the game uses.

## What does this setting do?

Every action, option and button explains itself:

- **Bindings**: actions show the game's own names (e.g. "Toggle Decoupled Mode" instead of
  `v_ifcs_toggle_vector_decoupling`). Hover a row for a one-line summary; select it to read it in the
  **What does it do?** panel, and press **More** for details, the game default, where to find it in the
  game's menus, and the internal ID. Hover a column title (js1, js2...) to see which device it is.
  Tick **Game IDs** to see the internal names again. Search also matches descriptions.
- **Stick tuning** tab: the deadzones, curves and inversions saved in your profile, each explained.
- **Settings**: a short description under every setting, and ⓘ for the full story.
- Buttons and checkboxes: hover for a summary, right-click for more. **Help** (top right) lists what each tab is for.

Where the text comes from: the game's own names and descriptions are read from `Data.p4k`
(`Data\Localization\english\global.ini`) after the patch check has run once, and saved next to the
default-binding snapshots. On top of that the app ships its own plain-language help in
`scpm/data/descriptions.json`. You can add or replace any text with your own notes
(**Settings > Edit my own notes...**, saved as `descriptions.json` in the data folder).

## VKB sticks (VKB tab)

VKB sticks keep their own settings (calibration, deadzones, curves, button
functions) on the stick, written there by VKB's tool VKBDevCfg. A USER wipe
never touches them, but a Default reset or a firmware update can. The VKB tab:

- lists your VKB controllers with PID, firmware (read from Windows' USB
  descriptor) and layout. A stick split into two controllers shows as
  **half A** (more axes) and **half B**, whatever order Windows uses;
- **Test selected** opens the Controller test tab on that controller, with
  live axis values, all 128 buttons and the hats;
- **Device report**: a text summary to save or attach to a support request;
- **Open VKBDevCfg** starts VKB's tool (found in Downloads, Desktop, Documents
  or Program Files, or set its path in Settings);
- keeps a library of the `.cfg` files VKBDevCfg saves (Get, then Save, then
  **Import files...** here). Each file is decoded offline to check it is intact
  and to show its firmware. **Compare with previous** shows which areas of the
  settings changed between two backups;
- **Back up from stick (experimental, opt-in in Settings)** reads the settings
  off each stick, like VKBDevCfg's Get, and saves a `.cfg` VKBDevCfg can Load.
  It only reads: the app has no code that writes to a stick, resets, calibrates
  or updates firmware. Verified by its authors on a Gladiator EVO R at firmware
  2.20.C, not yet on a Gladiator NXT.

The `.cfg` format and the read protocol come from the MIT-licensed
[vkbdevcfg-explained](https://github.com/brewer-corp/vkbdevcfg-explained)
notes.

## Add-ons page

### vJoy (virtual joystick)

[vJoy](https://github.com/BrunnerInnovation/vJoy) is a driver that adds virtual joysticks other
programs can move (Joystick Gremlin, later this app's own touch panel). The page walks through it
in four steps:

1. **Install vJoy** downloads `vJoySetup_v2.2.2.0_Win10_Win11.exe` (BrunnerInnovation's signed
   Windows 10/11 build) from GitHub, checks its SHA-256 against the one built into the app, and runs
   it through the Windows admin prompt (Inno Setup, `/SILENT /NORESTART`). Any other file is
   refused. An older vJoy (e.g. 2.1.9) must be removed first: **Remove old vJoy** runs its
   uninstaller; restart Windows after.
2. **Make device 1** runs vJoy's own `vJoyConfig 1 -f -a x y z rx ry rz sl0 sl1 -b 64` (8 axes,
   64 buttons). An existing vJoy device is never changed.
3. **Test** sweeps each axis once and presses button 1 through `vJoyInterface.dll`, then puts the
   device back to rest, and opens Controller test so you can watch. Only on your press, game closed.
4. **Star Citizen slot** shows which js number the game should give vJoy, and warns if it sits in
   front of your real sticks.

The installer is kept in `Documents\SC Profile Manager\Add-ons\vJoy`. The app never writes to
the VKB sticks.

### Community text packs

Installs and updates text packs such as [StarStrings](https://github.com/MrKraken/StarStrings),
which the game needs again after every patch.

- **Check for updates** asks GitHub for the newest release for the channel you are on
  (StarStrings: the `latest` release on LIVE, `latest-ptu` on PTU/EPTU).
- **Install / Update** downloads the zip and puts only its `Data\Localization\...` files into
  the channel folder, and adds the pack's `g_language` line to `user.cfg` without touching the
  rest of that file. The game must be closed. A file the app did not put there is copied aside
  first; **Remove** takes the pack out again, puts that file back and undoes the `user.cfg` line.
- The page warns when a pack was made for a different game build, when its files were removed
  (e.g. by the launcher's file check: **Reinstall** puts the last download back without the
  network), and at start-up when a newer release is out (Settings can turn that check off).
- **Add from GitHub** adds another pack by its GitHub page, if it publishes a zip release laid out
  the same way. Downloads and the record of what was installed live in
  `Documents\SC Profile Manager\Mods`.

## Command line

```
run.bat backup --label "before 4.5"
run.bat list-backups
run.bat restore 2026-11-28_201500_before_4.5
run.bat show layout_VKB3-23_exported --filter pitch
run.bat set actionmaps spaceship_movement v_pitch js1 y
run.bat devices
run.bat fix-order actionmaps --yes
run.bat patch-check [--file defaultProfile.xml] [--force]
```
Add `--channel PTU` to work on PTU.

## Development

```
py -m pip install pytest
py -m pytest
```
