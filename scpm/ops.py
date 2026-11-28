"""High-level actions shared by the GUI and the command line."""
from __future__ import annotations

from pathlib import Path

from . import backup, defaults, devices
from .config import Settings
from .game import GameChannel, find_channels, require_game_closed
from .profile import Profile


def channel(settings: Settings, name: str | None = None) -> GameChannel:
    name = name or settings.channel
    for ch in find_channels(settings.install_dir):
        if ch.name.upper() == name.upper():
            return ch
    return GameChannel(Path(settings.install_dir) / name)


def write_profile(settings: Settings, ch: GameChannel, prof: Profile, reason: str = "before_edit") -> Path:
    """The only way the app writes a game file: game must be closed, and the
    current file is copied aside first."""
    require_game_closed()
    backup.safety_copy(settings.backups_dir, ch, [prof.path], reason, settings.keep_auto_backups)
    return prof.save()


def startup_backup(settings: Settings, ch: GameChannel):
    if settings.auto_backup_on_start and backup.needs_backup(settings.backups_dir, ch):
        return backup.create_backup(settings.backups_dir, ch, "auto_on_start")
    return None


def all_profiles(ch: GameChannel) -> list[Profile]:
    out = []
    paths = list(ch.exported_profiles())
    if ch.actionmaps.exists():
        paths.insert(0, ch.actionmaps)
    for p in paths:
        try:
            out.append(Profile(p))
        except Exception:
            pass
    return out


def profile_key(prof: Profile) -> str:
    return prof.path.name


def plan_device_fix(settings: Settings, prof: Profile, devs: list[devices.Device] | None = None):
    """Returns (mapping, problems, current_slots)."""
    rs = devices.RoleStore.load(settings.roles_file)
    roles = rs.profiles.get(profile_key(prof))
    if not roles:
        return {}, [f"No device roles saved for {prof.path.name}. Tag its js slots on the Devices tab first."], {}
    if devs is None:
        devs = devices.enumerate_devices()
    current = rs.current_slots(devs)
    mapping, problems = devices.compute_remap(roles, current, prof.joystick_slots())
    return mapping, problems, current


def apply_device_fix(settings: Settings, ch: GameChannel, prof: Profile, mapping: dict[int, int]) -> int:
    if not mapping:
        return 0
    n = prof.remap_joysticks(mapping)
    write_profile(settings, ch, prof, "before_device_fix")
    # the profile's role tags move with the bindings
    rs = devices.RoleStore.load(settings.roles_file)
    roles = rs.profiles.get(profile_key(prof), {})
    rs.profiles[profile_key(prof)] = {str(mapping.get(int(k), int(k))): v for k, v in roles.items()}
    rs.save()
    return n


def patch_check(settings: Settings, ch: GameChannel, raw: bytes | None = None, force: bool = False):
    return defaults.run_patch_check(settings.defaults_dir, ch, settings.unp4k_path,
                                    all_profiles(ch), raw=raw, force=force)
