"""Where Star Citizen keeps things, and whether it is running."""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

GAME_EXE = "StarCitizen.exe"


@dataclass
class GameChannel:
    """One installed channel, e.g. ...\\StarCitizen\\LIVE"""
    root: Path

    @property
    def name(self) -> str:
        return self.root.name

    @property
    def client_dir(self) -> Path:
        # Windows is case-insensitive; on other systems try both spellings
        for cand in (self.root / "user" / "client" / "0",
                     self.root / "USER" / "Client" / "0"):
            if cand.exists():
                return cand
        return self.root / "user" / "client" / "0"

    @property
    def mappings_dir(self) -> Path:
        c = self.client_dir
        for cand in (c / "controls" / "mappings", c / "Controls" / "Mappings"):
            if cand.exists():
                return cand
        return c / "controls" / "mappings"

    @property
    def profile_dir(self) -> Path:
        c = self.client_dir
        for cand in (c / "Profiles" / "default", c / "profiles" / "default"):
            if cand.exists():
                return cand
        return c / "Profiles" / "default"

    @property
    def actionmaps(self) -> Path:
        return self.profile_dir / "actionmaps.xml"

    @property
    def attributes(self) -> Path:
        return self.profile_dir / "attributes.xml"

    @property
    def characters_dir(self) -> Path:
        """Saved looks from the character creator (.chf files)."""
        c = self.client_dir
        for cand in (c / "CustomCharacters", c / "customcharacters"):
            if cand.exists():
                return cand
        return c / "CustomCharacters"

    def custom_characters(self) -> list[Path]:
        d = self.characters_dir
        if not d.exists():
            return []
        return sorted(p for p in d.iterdir() if p.is_file())

    @property
    def data_p4k(self) -> Path:
        return self.root / "Data.p4k"

    def exported_profiles(self) -> list[Path]:
        d = self.mappings_dir
        if not d.exists():
            return []
        return sorted(p for p in d.iterdir() if p.suffix.lower() == ".xml")

    def build_id(self) -> str:
        """A string that changes whenever the game is patched."""
        manifest = self.root / "build_manifest.id"
        if manifest.exists():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8")).get("Data", {})
                parts = [data.get("Branch", ""), str(data.get("RequestedP4ChangeNum", "")
                                                      or data.get("Version", ""))]
                bid = "-".join(p for p in parts if p)
                if bid:
                    return bid.replace("/", "_").replace("\\", "_")
            except Exception:
                pass
        if self.data_p4k.exists():
            st = self.data_p4k.stat()
            return f"p4k-{int(st.st_mtime)}-{st.st_size}"
        return "unknown"


def find_channels(install_dir: str | Path) -> list[GameChannel]:
    root = Path(install_dir)
    if not root.exists():
        return []
    out = []
    for p in sorted(root.iterdir()):
        if p.is_dir() and ((p / "Data.p4k").exists() or (p / "user").exists()
                           or (p / "USER").exists() or (p / "Bin64").exists()):
            out.append(GameChannel(p))
    return out


def is_game_running() -> bool:
    if sys.platform != "win32":
        return False
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH"],
            capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        return GAME_EXE.lower() in out.lower()
    except Exception:
        return False


class GameRunningError(RuntimeError):
    pass


def require_game_closed() -> None:
    if is_game_running():
        raise GameRunningError(
            "Star Citizen is running. Close the game first: it overwrites "
            "its control files while it is open, so changes would be lost.")
