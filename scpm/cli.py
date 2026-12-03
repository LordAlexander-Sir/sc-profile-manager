"""Command line:  py -m scpm <command>   (no command opens the window)

  backup [--label X]           back up profiles + actionmaps.xml
  list-backups                 show backups for the channel
  restore <backup-name>        restore a backup (game must be closed)
  show <file> [--filter text]  print bindings of a profile
  set <file> <actionmap> <action> <device> <input|--unbind|--default>
  devices                      list controllers in Windows' order with roles
  fix-order <file> [--yes]     renumber js slots to today's device order
  patch-check [--file X] [--force]   diff default bindings vs last snapshot
Common: --channel LIVE|PTU     (no command: --classic opens the old Tkinter window)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import backup, devices, ops
from .config import Settings
from .profile import Profile


def _resolve(ch, name: str) -> Path:
    p = Path(name)
    if p.exists():
        return p
    if name.lower() == "actionmaps":
        return ch.actionmaps
    cand = ch.mappings_dir / name
    if cand.exists():
        return cand
    cand = ch.mappings_dir / (name + ".xml")
    if cand.exists():
        return cand
    raise SystemExit(f"Profile not found: {name}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scpm", description="Star Citizen control profile manager")
    ap.add_argument("--channel")
    ap.add_argument("--classic", action="store_true", help="open the classic Tkinter window")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("backup"); b.add_argument("--label", default="")
    sub.add_parser("list-backups")
    r = sub.add_parser("restore"); r.add_argument("name")
    s = sub.add_parser("show"); s.add_argument("file"); s.add_argument("--filter", default="")
    st = sub.add_parser("set")
    for a in ("file", "actionmap", "action", "device"):
        st.add_argument(a)
    st.add_argument("input", nargs="?")
    st.add_argument("--unbind", action="store_true")
    st.add_argument("--default", action="store_true")
    sub.add_parser("devices")
    f = sub.add_parser("fix-order"); f.add_argument("file"); f.add_argument("--yes", action="store_true")
    pc = sub.add_parser("patch-check"); pc.add_argument("--file"); pc.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    if not args.cmd:
        from .webgui import run as run_web
        if args.classic or not run_web():
            from .gui import run
            run()
        return 0

    settings = Settings.load()
    ch = ops.channel(settings, args.channel)

    if args.cmd == "backup":
        bs = backup.create_backup(settings.backups_dir, ch, args.label)
        print(f"Backed up {len(bs.files)} files to {bs.path}")
    elif args.cmd == "list-backups":
        for bs in backup.list_backups(settings.backups_dir, ch):
            print(f"{bs.name:40} {len(bs.files):3} files  build {bs.manifest.get('build', '?')}")
    elif args.cmd == "restore":
        sets = {b.name: b for b in backup.list_backups(settings.backups_dir, ch, include_auto=True)}
        if args.name not in sets:
            raise SystemExit(f"No backup named {args.name}")
        for p in backup.restore_backup(settings.backups_dir, ch, sets[args.name],
                                       keep_auto=settings.keep_auto_backups):
            print(f"restored {p}")
    elif args.cmd == "show":
        prof = Profile(_resolve(ch, args.file))
        print(f"{prof.name} ({prof.kind})")
        for d in prof.devices():
            print(f"  {d['type']}{d['instance']}: {d['product']}")
        for (am, ac), bnd in sorted(prof.bindings().items()):
            line = f"{am}/{ac}: " + ", ".join(f"{k}={v or '(unbound)'}" for k, v in sorted(bnd.inputs.items()))
            if args.filter.lower() in line.lower():
                print("  " + line)
    elif args.cmd == "set":
        prof = Profile(_resolve(ch, args.file))
        val = None if args.default else ("" if args.unbind else args.input)
        if val is None and not args.default:
            raise SystemExit("give an input, --unbind or --default")
        prof.set_binding(args.actionmap, args.action, args.device, val)
        print(f"saved {ops.write_profile(settings, ch, prof)}")
    elif args.cmd == "devices":
        rs = devices.RoleStore.load(settings.roles_file)
        devs = devices.enumerate_devices()
        if not devs:
            print("No game controllers found (this command needs Windows).")
        for d in devs:
            print(f"js{d.order}: {d.name:32} axes {d.axes:2} buttons {d.buttons:3} hats {d.povs}  "
                  f"role: {rs.role_of(d) or '-'}\n      instance {d.instance_guid}  product {d.product_guid}")
        for g in devices.ambiguous_groups(devs):
            print(f"\nNOTE: {len(g)} devices share the name '{g[0].name}'. "
                  "They are told apart by axis/button counts and instance GUID.")
    elif args.cmd == "fix-order":
        prof = Profile(_resolve(ch, args.file))
        mapping, problems, current = ops.plan_device_fix(settings, prof)
        for p in problems:
            print("problem:", p)
        if not mapping:
            print("Device order already matches this profile." if not problems else "Nothing changed.")
            return 1 if problems else 0
        print("Renumber: " + ", ".join(f"js{a} -> js{b}" for a, b in sorted(mapping.items())))
        if not args.yes and input("Apply? [y/N] ").strip().lower() != "y":
            return 1
        n = ops.apply_device_fix(settings, ch, prof, mapping)
        print(f"Updated {n} bindings in {prof.path}")
    elif args.cmd == "patch-check":
        raw = Path(args.file).read_bytes() if args.file else None
        rep, snap = ops.patch_check(settings, ch, raw=raw, force=args.force)
        if rep is None:
            print(f"Default-bindings snapshot for build {snap.build} ({len(snap.actions)} actions) is "
                  "current. The next patch will be compared with it (use --force to re-read).")
        else:
            print(rep.to_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
