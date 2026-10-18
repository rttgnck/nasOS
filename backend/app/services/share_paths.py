"""Where shares may live, and what is actually at a share's path.

Shares belong either under the nasOS storage folder (/srv/nasos/shares) or on a disk
mounted under /mnt. A path under /mnt that isn't on a mounted disk is just an empty
folder on the system SD card, which is how a share can look empty while the disk it was
meant for still has its files. These helpers let the API refuse such paths and let the
UI show which disk a share is on.

In dev mode (macOS) the same layout is emulated under <data_dir>/devfs so the folder
picker can be exercised without a Pi.
"""

import os
from itertools import islice
from pathlib import Path

from app.core.config import settings
from app.services.sata_storage_service import get_mounted_volumes

SHARES_ROOT = "/srv/nasos/shares"
_HIDDEN = {"lost+found", "System Volume Information", "$RECYCLE.BIN"}
_COUNT_CAP = 1000          # stop counting folder entries past this
_MAX_DIRS = 500            # folders returned per listing


class SharePathError(ValueError):
    """The path can't be used for a share; the message is shown to the user."""


class FolderMissing(SharePathError):
    """The path is acceptable but the folder doesn't exist yet."""


def _devfs() -> Path:
    return Path(settings.data_dir) / "devfs"


def _host(path: str) -> str:
    """Real filesystem location of a NAS path (identity on the Pi)."""
    if not settings.dev_mode:
        return path
    return str(_devfs() / path.lstrip("/"))


def _seed_devfs(volumes: list[dict]) -> None:
    samples = {
        SHARES_ROOT: ["Documents", "Photos"],
        **{v["mountpoint"]: ["MEDIA/Movies", "MEDIA/TV", "Backups"] for v in volumes[:1]},
        **{v["mountpoint"]: [] for v in volumes[1:]},
    }
    for root, subdirs in samples.items():
        Path(_host(root)).mkdir(parents=True, exist_ok=True)
        for sub in subdirs:
            Path(_host(root), sub).mkdir(parents=True, exist_ok=True)


def roots() -> list[dict]:
    """Top-level places a share can live: the nasOS storage folder and each mounted disk."""
    volumes = [v for v in get_mounted_volumes() if v.get("mountpoint", "").startswith("/mnt/")]
    if settings.dev_mode:
        _seed_devfs(volumes)
    out = [{
        "name": "nasOS storage",
        "path": SHARES_ROOT,
        "kind": "system",
        "device": None,
        "size_bytes": None,
    }]
    for v in sorted(volumes, key=lambda v: v["mountpoint"]):
        if not Path(_host(v["mountpoint"])).is_dir():
            continue
        out.append({
            "name": v.get("label") or v.get("name") or v["mountpoint"],
            "path": v["mountpoint"],
            "kind": "disk",
            "device": v.get("name"),
            "size_bytes": v.get("size_bytes"),
        })
    return out


def _normalize(path: str) -> str:
    path = (path or "").strip()
    if not path.startswith("/"):
        raise SharePathError("Use a full folder path, starting with /")
    return os.path.normpath(path)


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _root_for(path: str, all_roots: list[dict]) -> dict | None:
    """The most specific root containing path (a disk wins over a parent folder)."""
    matches = [r for r in all_roots if _inside(path, r["path"])]
    return max(matches, key=lambda r: len(r["path"]), default=None)


def _count_entries(host_path: str) -> int | None:
    try:
        with os.scandir(host_path) as it:
            return sum(1 for e in islice(it, _COUNT_CAP + 1) if e.name not in _HIDDEN)
    except OSError:
        return None


def _location(root: dict | None) -> dict | None:
    if root is None:
        return None
    return {k: root[k] for k in ("name", "path", "kind", "device")}


def check(path: str, all_roots: list[dict] | None = None) -> dict:
    """Describe a share path: where it is, whether it exists, and anything wrong with it."""
    all_roots = roots() if all_roots is None else all_roots
    try:
        norm = _normalize(path)
    except SharePathError as e:
        return {"path": path, "exists": False, "location": None, "item_count": None, "error": str(e), "warning": None}

    root = _root_for(norm, all_roots)
    host = _host(norm)
    exists = Path(host).is_dir()
    item_count = _count_entries(host) if exists else None

    error = warning = None
    if root is None:
        if _inside(norm, "/mnt"):
            mount = "/".join(norm.split("/")[:3])
            error = (f"No disk is mounted at {mount}. A share here would be an empty folder on the "
                     "system SD card. Pick a folder on one of the mounted disks instead.")
        else:
            error = f"Shares must be inside {SHARES_ROOT} or on a disk mounted under /mnt."
    elif not exists:
        warning = "This folder doesn't exist yet."
    elif item_count == 0:
        warning = "This folder is empty."

    return {
        "path": norm,
        "exists": exists,
        "location": _location(root),
        "item_count": item_count,
        "error": error,
        "warning": warning,
    }


def validate(path: str, *, create: bool) -> str:
    """Return the normalized path, or raise SharePathError / FolderMissing."""
    info = check(path)
    if info["error"]:
        raise SharePathError(info["error"])
    if not info["exists"] and not create:
        raise FolderMissing(f"The folder {info['path']} doesn't exist.")
    return info["path"]


def list_folder(path: str | None) -> dict:
    """Folder picker data: the roots when path is empty, otherwise the folders inside path."""
    all_roots = roots()
    if not path:
        return {"path": None, "parent": None, "roots": all_roots, "dirs": []}

    info = check(path, all_roots)
    if info["error"]:
        raise SharePathError(info["error"])
    if not info["exists"]:
        raise FolderMissing(f"The folder {info['path']} doesn't exist.")

    norm = info["path"]
    root = _root_for(norm, all_roots)
    dirs = []
    try:
        with os.scandir(_host(norm)) as it:
            entries = sorted(
                (e for e in it if e.is_dir(follow_symlinks=False)
                 and not e.name.startswith(".") and e.name not in _HIDDEN),
                key=lambda e: e.name.lower(),
            )
    except OSError:
        entries = []
    for e in entries[:_MAX_DIRS]:
        dirs.append({
            "name": e.name,
            "path": f"{norm.rstrip('/')}/{e.name}",
            "item_count": _count_entries(e.path),
        })

    parent = None if norm == root["path"] else os.path.dirname(norm)
    return {**info, "parent": parent, "roots": all_roots, "dirs": dirs}
