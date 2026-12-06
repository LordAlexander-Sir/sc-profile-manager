"""Settings and well-known locations.

Everything the manager keeps (backups, default-profile snapshots, device
roles) lives OUTSIDE the Star Citizen USER folder, so a USER wipe never
takes it with it. By default that is  Documents\\SC Profile Manager.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_NAME = "SC Profile Manager"
DEFAULT_INSTALL = Path(r"C:\Program Files\Roberts Space Industries\StarCitizen")
CHANNELS = ["LIVE", "PTU", "EPTU", "TECH-PREVIEW", "HOTFIX"]


def documents_dir() -> Path:
    """The real Documents folder (follows OneDrive redirection on Windows)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            # CSIDL_PERSONAL = 5 (My Documents), SHGFP_TYPE_CURRENT = 0
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def default_data_dir() -> Path:
    env = os.environ.get("SCPM_DATA_DIR")
    if env:
        return Path(env)
    return documents_dir() / APP_NAME


def settings_path() -> Path:
    env = os.environ.get("SCPM_SETTINGS")
    if env:
        return Path(env)
    base = Path(os.environ.get("APPDATA", Path.home() / ".config"))
    return base / "SCProfileManager" / "settings.json"


@dataclass
class Settings:
    install_dir: str = str(DEFAULT_INSTALL)
    channel: str = "LIVE"
    data_dir: str = field(default_factory=lambda: str(default_data_dir()))
    unp4k_path: str = ""          # optional: path to unp4k.exe
    auto_backup_on_start: bool = True
    patch_check_on_start: bool = True
    keep_auto_backups: int = 30
    vkbdevcfg_path: str = ""      # optional: path to VKBDevCfg-C.exe (found automatically otherwise)
    vkb_stick_read: bool = False  # experimental: allow reading VKB settings straight off the sticks
    mods_check_on_start: bool = True  # ask GitHub for newer community packs (only when one is installed)

    # ---- persistence -------------------------------------------------
    @classmethod
    def load(cls) -> "Settings":
        p = settings_path()
        s = cls()
        if p.exists():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                for k, v in raw.items():
                    if hasattr(s, k):
                        setattr(s, k, v)
            except Exception:
                pass
        return s

    def save(self) -> None:
        p = settings_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    # ---- derived paths ----------------------------------------------
    @property
    def data(self) -> Path:
        return Path(self.data_dir)

    @property
    def backups_dir(self) -> Path:
        return self.data / "Backups"

    @property
    def defaults_dir(self) -> Path:
        return self.data / "Defaults"

    @property
    def vkb_dir(self) -> Path:
        return self.data / "VKB"

    @property
    def roles_file(self) -> Path:
        return self.data / "device_roles.json"
