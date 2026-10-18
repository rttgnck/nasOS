import asyncio
import json
import logging
import mimetypes
import os
import platform
import shutil
import subprocess
import uuid
from pathlib import Path

import aiofiles
from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile, File
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_log = logging.getLogger(__name__)

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.share import Share
from app.services.sata_storage_service import get_mounted_volumes, scan_and_automount

router = APIRouter(prefix="/api/files", tags=["files"])

# Default browsable root — will be configurable
BROWSE_ROOT = Path(os.environ.get("NASOS_BROWSE_ROOT", Path.home()))

# Share path prefix used by the frontend
_SHARE_PREFIX = "@shares/"
_DISK_PREFIX = "@disks/"


def _safe_path(relative: str) -> Path:
    """Resolve a relative path within the appropriate root.

    Paths starting with ``@shares/ShareName/...`` are resolved against that
    share's filesystem path.  All other paths resolve against BROWSE_ROOT (Home).
    """
    root, rel = _resolve_root_and_rel(relative)
    resolved = (root / rel).resolve()
    if not str(resolved).startswith(str(root.resolve())):
        raise HTTPException(status_code=403, detail="Path traversal denied")
    return resolved


def _resolve_root_and_rel(relative: str) -> tuple[Path, str]:
    """Return (filesystem_root, relative_path) for a given frontend path."""
    if relative.startswith(_SHARE_PREFIX):
        rest = relative[len(_SHARE_PREFIX):]
        parts = rest.split("/", 1)
        share_name = parts[0]
        sub_path = parts[1] if len(parts) > 1 else ""
        share_root = _get_share_root(share_name)
        if share_root is None:
            raise HTTPException(status_code=404, detail=f"Share not found: {share_name}")
        return share_root, sub_path
    if relative.startswith(_DISK_PREFIX):
        rest = relative[len(_DISK_PREFIX):]
        parts = rest.split("/", 1)
        disk_label = parts[0]
        sub_path = parts[1] if len(parts) > 1 else ""
        disk_root = _get_disk_root(disk_label)
        if disk_root is None:
            raise HTTPException(status_code=404, detail=f"Disk not found: {disk_label}")
        return disk_root, sub_path
    return BROWSE_ROOT, relative


def _make_relative(target: Path, relative_input: str) -> str:
    """Return a frontend-friendly relative path for a resolved filesystem path.

    Re-attaches the @shares/ prefix when the original request targeted a share.
    """
    root, _ = _resolve_root_and_rel(relative_input)
    try:
        return str(target.relative_to(root))
    except ValueError:
        return str(target.relative_to(BROWSE_ROOT))


def _share_prefix_for(relative_input: str) -> str:
    """Return the @shares/Name/ or @disks/Label/ prefix if applicable, else ''."""
    if relative_input.startswith(_SHARE_PREFIX):
        rest = relative_input[len(_SHARE_PREFIX):]
        share_name = rest.split("/", 1)[0]
        return f"{_SHARE_PREFIX}{share_name}/"
    if relative_input.startswith(_DISK_PREFIX):
        rest = relative_input[len(_DISK_PREFIX):]
        disk_label = rest.split("/", 1)[0]
        return f"{_DISK_PREFIX}{disk_label}/"
    return ""


# Cache of share name → filesystem path (refreshed per-request via _get_share_root)
_share_cache: dict[str, Path] = {}

# Cache of disk label → mount path (refreshed when /roots is called)
_disk_cache: dict[str, Path] = {}


def _get_share_root(share_name: str) -> Path | None:
    """Synchronously look up a share's root path from the cache.

    The cache is populated by the /roots endpoint and by a startup refresh.
    Falls back to scanning the DB synchronously if needed (SQLite allows this
    in a pinch since we use the same file).
    """
    if share_name in _share_cache:
        return _share_cache[share_name]
    # Fall back to reading the DB synchronously (only for SQLite)
    import sqlite3
    from app.core.config import settings
    try:
        conn = sqlite3.connect(str(settings.db_path))
        row = conn.execute(
            "SELECT path FROM shares WHERE name = ? AND enabled = 1", (share_name,)
        ).fetchone()
        conn.close()
        if row:
            _share_cache[share_name] = Path(row[0])
            return _share_cache[share_name]
    except Exception:
        pass
    return None


async def _refresh_share_cache(db: AsyncSession):
    result = await db.execute(select(Share).where(Share.enabled == True))
    shares = result.scalars().all()
    _share_cache.clear()
    for s in shares:
        _share_cache[s.name] = Path(s.path)


def _refresh_disk_cache():
    """Rebuild the disk label → mountpoint cache from mounted volumes."""
    _disk_cache.clear()
    for vol in get_mounted_volumes():
        label = vol.get("label") or vol.get("name", "")
        mp = vol.get("mountpoint", "")
        if label and mp:
            _disk_cache[label] = Path(mp)


def _get_disk_root(disk_label: str) -> Path | None:
    """Look up a mounted disk's root path by label."""
    if disk_label in _disk_cache:
        return _disk_cache[disk_label]
    _refresh_disk_cache()
    return _disk_cache.get(disk_label)


# --- Roots (browsable locations) ---

@router.get("/roots")
async def get_roots(db: AsyncSession = Depends(get_db)):
    """Return all browsable root locations (Home + mounted disks + enabled shares)."""
    await asyncio.to_thread(scan_and_automount)
    await _refresh_share_cache(db)
    _refresh_disk_cache()

    roots = [{"id": "home", "name": "Home", "path": "", "icon": "home"}]

    # Mounted disks
    for vol in get_mounted_volumes():
        label = vol.get("label") or vol.get("name", "")
        mp = vol.get("mountpoint", "")
        if not label or not mp:
            continue
        roots.append({
            "id": f"disk-{vol['name']}",
            "name": label,
            "path": f"{_DISK_PREFIX}{label}",
            "icon": "disk",
            "description": f"{vol.get('fstype', '')} · {mp}",
        })

    # Shares
    result = await db.execute(
        select(Share).where(Share.enabled == True).order_by(Share.name)
    )
    for share in result.scalars().all():
        roots.append({
            "id": f"share-{share.id}",
            "name": share.name,
            "path": f"{_SHARE_PREFIX}{share.name}",
            "icon": "share",
            "description": share.description or "",
            "protocol": share.protocol,
        })
    return {"roots": roots}


# --- List ---

@router.get("/list")
async def list_files(path: str = Query("", description="Relative path from browse root")):
    target = _safe_path(path)
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found")
    if not target.is_dir():
        raise HTTPException(status_code=400, detail="Not a directory")

    root, _ = _resolve_root_and_rel(path)
    prefix = _share_prefix_for(path)

    entries = []
    try:
        for entry in sorted(target.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
            rel_path = prefix + str(entry.relative_to(root))
            try:
                stat = entry.stat()
                entries.append({
                    "name": entry.name,
                    "path": rel_path,
                    "is_dir": entry.is_dir(),
                    "size": stat.st_size if entry.is_file() else None,
                    "modified": stat.st_mtime,
                    "permissions": oct(stat.st_mode)[-3:],
                })
            except PermissionError:
                entries.append({
                    "name": entry.name,
                    "path": rel_path,
                    "is_dir": entry.is_dir(),
                    "size": None,
                    "modified": None,
                    "permissions": "---",
                })
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied")

    # Compute parent path
    if not path or path == prefix.rstrip("/"):
        parent_path = None
    elif path.startswith(_SHARE_PREFIX):
        rest = path[len(prefix):]
        parent_rel = str(Path(rest).parent)
        parent_path = prefix + parent_rel if parent_rel != "." else prefix.rstrip("/")
    else:
        parent_path = str(Path(path).parent) if path else None

    return {
        "path": path or "/",
        "parent": parent_path,
        "entries": entries,
    }


# --- Tree (for sidebar) ---

@router.get("/tree")
async def directory_tree(path: str = Query("", description="Relative path"), depth: int = Query(1, ge=1, le=5)):
    """Return directory tree for sidebar navigation."""
    target = _safe_path(path)
    if not target.exists() or not target.is_dir():
        raise HTTPException(status_code=404, detail="Directory not found")

    root, _ = _resolve_root_and_rel(path)
    prefix = _share_prefix_for(path)

    def build_tree(dir_path: Path, current_depth: int) -> list:
        if current_depth <= 0:
            return []
        result = []
        try:
            for entry in sorted(dir_path.iterdir(), key=lambda e: e.name.lower()):
                if entry.is_dir() and not entry.name.startswith('.'):
                    result.append({
                        "name": entry.name,
                        "path": prefix + str(entry.relative_to(root)),
                        "children": build_tree(entry, current_depth - 1) if current_depth > 1 else [],
                        "has_children": any(e.is_dir() for e in entry.iterdir()) if current_depth == 1 else None,
                    })
        except PermissionError:
            pass
        return result

    return {"path": path or "/", "children": build_tree(target, depth)}


# --- Search ---

@router.get("/search")
async def search_files(
    path: str = Query("", description="Directory to search in"),
    query: str = Query(..., min_length=1, description="Search term"),
    max_results: int = Query(100, ge=1, le=500),
):
    """Search for files by name (case-insensitive substring match)."""
    target = _safe_path(path)
    if not target.exists() or not target.is_dir():
        raise HTTPException(status_code=404, detail="Directory not found")

    root, _ = _resolve_root_and_rel(path)
    prefix = _share_prefix_for(path)
    results = []
    query_lower = query.lower()

    def search_recursive(dir_path: Path, depth: int = 0):
        if depth > 10 or len(results) >= max_results:
            return
        try:
            for entry in dir_path.iterdir():
                if len(results) >= max_results:
                    return
                if query_lower in entry.name.lower():
                    try:
                        stat = entry.stat()
                        results.append({
                            "name": entry.name,
                            "path": prefix + str(entry.relative_to(root)),
                            "is_dir": entry.is_dir(),
                            "size": stat.st_size if entry.is_file() else None,
                            "modified": stat.st_mtime,
                        })
                    except PermissionError:
                        pass
                if entry.is_dir() and not entry.name.startswith('.'):
                    search_recursive(entry, depth + 1)
        except PermissionError:
            pass

    search_recursive(target)
    return {"query": query, "path": path, "results": results}


# --- File Operations ---

class FileOpRequest(BaseModel):
    source: str
    destination: str


class RenameRequest(BaseModel):
    path: str
    new_name: str


class MkdirRequest(BaseModel):
    path: str
    name: str


class DeleteRequest(BaseModel):
    paths: list[str]


@router.post("/copy")
async def copy_files(req: FileOpRequest):
    src = _safe_path(req.source)
    dst = _safe_path(req.destination)
    if not src.exists():
        raise HTTPException(status_code=404, detail="Source not found")
    if not dst.is_dir():
        raise HTTPException(status_code=400, detail="Destination must be a directory")

    target = dst / src.name
    # Handle name collision
    if target.exists():
        stem = src.stem
        suffix = src.suffix
        counter = 1
        while target.exists():
            target = dst / f"{stem} ({counter}){suffix}"
            counter += 1

    try:
        if src.is_dir():
            shutil.copytree(str(src), str(target))
        else:
            shutil.copy2(str(src), str(target))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied")

    dst_prefix = _share_prefix_for(req.destination)
    dst_root, _ = _resolve_root_and_rel(req.destination)
    return {"status": "ok", "destination": dst_prefix + str(target.relative_to(dst_root))}


@router.post("/move")
async def move_files(req: FileOpRequest):
    src = _safe_path(req.source)
    dst = _safe_path(req.destination)
    if not src.exists():
        raise HTTPException(status_code=404, detail="Source not found")
    if not dst.is_dir():
        raise HTTPException(status_code=400, detail="Destination must be a directory")

    target = dst / src.name
    try:
        shutil.move(str(src), str(target))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied")

    dst_prefix = _share_prefix_for(req.destination)
    dst_root, _ = _resolve_root_and_rel(req.destination)
    return {"status": "ok", "destination": dst_prefix + str(target.relative_to(dst_root))}


@router.post("/rename")
async def rename_file(req: RenameRequest):
    src = _safe_path(req.path)
    if not src.exists():
        raise HTTPException(status_code=404, detail="File not found")
    if '/' in req.new_name or '\\' in req.new_name:
        raise HTTPException(status_code=400, detail="Invalid filename")

    target = src.parent / req.new_name
    if target.exists():
        raise HTTPException(status_code=409, detail="A file with that name already exists")

    try:
        src.rename(target)
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied")

    prefix = _share_prefix_for(req.path)
    root, _ = _resolve_root_and_rel(req.path)
    return {"status": "ok", "new_path": prefix + str(target.relative_to(root))}


@router.post("/mkdir")
async def make_directory(req: MkdirRequest):
    parent = _safe_path(req.path)
    if not parent.is_dir():
        raise HTTPException(status_code=400, detail="Parent must be a directory")
    if '/' in req.name or '\\' in req.name:
        raise HTTPException(status_code=400, detail="Invalid folder name")

    target = parent / req.name
    if target.exists():
        raise HTTPException(status_code=409, detail="Already exists")

    try:
        target.mkdir()
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied")

    prefix = _share_prefix_for(req.path)
    root, _ = _resolve_root_and_rel(req.path)
    return {"status": "ok", "path": prefix + str(target.relative_to(root))}


def _delete_path(target: Path) -> tuple[str | None, bool]:
    """Delete a file or folder tree. Returns (error message or None, needs_admin)."""
    problems: list[BaseException] = []

    def onerror(_func, _path, exc_info):
        problems.append(exc_info[1])

    try:
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(str(target), onerror=onerror)
        else:
            target.unlink()
    except OSError as e:
        problems.append(e)
    if not problems:
        return None, False
    if any(isinstance(p, PermissionError) for p in problems):
        # Usually files created by root (e.g. by a Docker container)
        return "Permission denied: some files belong to another user", True
    first = problems[0]
    reason = getattr(first, "strerror", None) or str(first)
    return f"Could not delete: {reason}", False


def _is_root_location(target: Path, frontend_path: str) -> bool:
    """A share, disk or home folder itself (not something inside it)."""
    root, _ = _resolve_root_and_rel(frontend_path)
    return target.resolve() == root.resolve()


@router.post("/delete")
async def delete_files(req: DeleteRequest):
    """Delete files/folders. Failures are listed per path; `needs_admin` marks permission problems
    the UI can retry with /delete-admin."""
    deleted = []
    errors = []
    for p in req.paths:
        target = _safe_path(p)
        if not target.exists() and not target.is_symlink():
            errors.append({"path": p, "error": "Not found", "needs_admin": False})
            continue
        if _is_root_location(target, p):
            errors.append({"path": p, "error": "A whole share, disk or home folder can't be deleted here",
                           "needs_admin": False})
            continue
        error, needs_admin = await asyncio.to_thread(_delete_path, target)
        if error:
            errors.append({"path": p, "error": error, "needs_admin": needs_admin})
        else:
            deleted.append(p)

    return {"deleted": deleted, "errors": errors}


class AdminDeleteRequest(BaseModel):
    paths: list[str]
    password: str


@router.post("/delete-admin")
async def delete_files_admin(req: AdminDeleteRequest, request: Request,
                             current_user: dict = Depends(get_current_user)):
    """Delete items the nasOS service can't, after re-checking the user's password.

    Only administrators (members of the sudo group) may do this. The privileged helper
    re-validates every path: it must be inside a share, a mounted disk or a home folder.
    """
    from app.api.auth import _check_rate_limit, _record_attempt, authenticate_user

    client_ip = request.client.host if request.client else "unknown"
    _check_rate_limit(client_ip)
    user = await asyncio.to_thread(authenticate_user, current_user["username"], req.password)
    if not user:
        _record_attempt(client_ip)
        raise HTTPException(status_code=403, detail="Wrong password")
    if "sudo" not in user.get("groups", []):
        raise HTTPException(status_code=403, detail="Only administrators can delete files that belong to other users")

    deleted, errors = [], []
    for p in req.paths:
        target = _safe_path(p)
        if not target.exists() and not target.is_symlink():
            errors.append({"path": p, "error": "Not found"})
            continue
        if _is_root_location(target, p):
            errors.append({"path": p, "error": "A whole share, disk or home folder can't be deleted here"})
            continue
        # Absolute path without following a symlink at the end (the helper removes the link itself)
        abs_path = str(target.parent.resolve() / target.name)
        ok, detail = await asyncio.to_thread(_admin_delete, abs_path)
        if ok:
            _log.info("admin delete by %s: %s", current_user["username"], abs_path)
            deleted.append(p)
        else:
            errors.append({"path": p, "error": detail})
    return {"deleted": deleted, "errors": errors}


def _admin_delete(abs_path: str) -> tuple[bool, str]:
    if platform.system() != "Linux":
        # Dev (macOS): no root helper; just delete
        error, _ = _delete_path(Path(abs_path))
        return (error is None, error or "")
    try:
        result = subprocess.run(["sudo", "/opt/nasos/scripts/share-helper.sh", "delete-path", abs_path],
                                capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"Could not run the delete helper: {e}"
    if result.returncode != 0:
        return False, (result.stderr or result.stdout).strip() or f"exit code {result.returncode}"
    return True, ""


# --- Upload / Download ---

@router.post("/upload")
async def upload_file(
    path: str = Query("", description="Directory to upload into"),
    file: UploadFile = File(...),
):
    target_dir = _safe_path(path)
    if not target_dir.is_dir():
        raise HTTPException(status_code=400, detail="Target must be a directory")

    filename = file.filename or "upload"
    # Sanitize filename
    filename = filename.replace('/', '_').replace('\\', '_')
    target = target_dir / filename

    try:
        async with aiofiles.open(str(target), "wb") as f:
            while chunk := await file.read(1024 * 64):
                await f.write(chunk)
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied")

    prefix = _share_prefix_for(path)
    root, _ = _resolve_root_and_rel(path)
    stat = target.stat()
    return {
        "status": "ok",
        "name": filename,
        "path": prefix + str(target.relative_to(root)),
        "size": stat.st_size,
    }


@router.get("/download")
async def download_file(path: str = Query(..., description="File to download")):
    target = _safe_path(path)
    if not target.exists():
        raise HTTPException(status_code=404, detail="File not found")
    if not target.is_file():
        raise HTTPException(status_code=400, detail="Cannot download a directory")

    return FileResponse(
        path=str(target),
        filename=target.name,
        media_type="application/octet-stream",
    )


# --- Stream (for media playback with range support) ---

@router.get("/stream")
async def stream_file(
    request: Request,
    path: str = Query(..., description="File to stream"),
):
    """Serve a file with correct MIME type and HTTP range request support."""
    target = _safe_path(path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    file_size = target.stat().st_size
    content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"

    range_header = request.headers.get("range")
    if range_header:
        range_spec = range_header.strip().lower().replace("bytes=", "")
        parts = range_spec.split("-")
        start = int(parts[0]) if parts[0] else 0
        end = int(parts[1]) if len(parts) > 1 and parts[1] else file_size - 1
        end = min(end, file_size - 1)
        length = end - start + 1

        async def ranged_chunks():
            async with aiofiles.open(str(target), "rb") as f:
                await f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk_size = min(65536, remaining)
                    data = await f.read(chunk_size)
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        return StreamingResponse(
            ranged_chunks(),
            status_code=206,
            media_type=content_type,
            headers={
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(length),
            },
        )

    return FileResponse(
        path=str(target),
        media_type=content_type,
        headers={"Accept-Ranges": "bytes"},
    )


# --- Media info (ffprobe) ---

async def _ffprobe_full(file_path: str) -> dict:
    """Run ffprobe and return the parsed JSON with streams + format info."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "quiet", "-print_format", "json",
            "-show_streams", "-show_format", file_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        return json.loads(stdout)
    except Exception as e:
        _log.warning("ffprobe failed for %s: %s", file_path, e)
        return {}


async def _ffprobe_codecs(file_path: str) -> tuple[str, str]:
    """Return (video_codec, audio_codec) for a file using ffprobe."""
    data = await _ffprobe_full(file_path)
    v_codec = ""
    a_codec = ""
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and not v_codec:
            v_codec = s.get("codec_name", "")
        elif s.get("codec_type") == "audio" and not a_codec:
            a_codec = s.get("codec_name", "")
    return v_codec, a_codec


@router.get("/media-info")
async def media_info(
    path: str = Query(..., description="Media file to probe"),
):
    """Return duration and codec info for a media file via ffprobe."""
    target = _safe_path(path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    data = await _ffprobe_full(str(target))
    if not data:
        raise HTTPException(status_code=500, detail="ffprobe failed")

    fmt = data.get("format", {})
    duration = None
    try:
        duration = float(fmt.get("duration", 0))
    except (ValueError, TypeError):
        pass

    # Fall back to stream-level duration
    if not duration:
        for s in data.get("streams", []):
            try:
                d = float(s.get("duration", 0))
                if d > 0:
                    duration = d
                    break
            except (ValueError, TypeError):
                continue

    v_codec = ""
    a_codec = ""
    width = 0
    height = 0
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and not v_codec:
            v_codec = s.get("codec_name", "")
            width = s.get("width", 0)
            height = s.get("height", 0)
        elif s.get("codec_type") == "audio" and not a_codec:
            a_codec = s.get("codec_name", "")

    return {
        "duration": duration or 0,
        "video_codec": v_codec,
        "audio_codec": a_codec,
        "width": width,
        "height": height,
        "format": fmt.get("format_name", ""),
        "size_bytes": int(fmt.get("size", 0)),
    }


# --- Transcode (for non-browser-native video formats) ---

# Track active transcode subprocesses so the frontend can kill them on
# window close.  Maps session_id → asyncio.subprocess.Process.
_active_transcodes: dict[str, asyncio.subprocess.Process] = {}


def _cleanup_transcode(session_id: str, proc: asyncio.subprocess.Process) -> None:
    """Kill an ffmpeg process and remove it from the active set."""
    _active_transcodes.pop(session_id, None)
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass  # already exited


@router.get("/transcode")
async def transcode_file(
    path: str = Query(..., description="Video file to transcode"),
    ss: float = Query(0, description="Start time in seconds for seeking"),
    sid: str = Query("", description="Client-provided session ID for cleanup tracking"),
):
    """Transcode a video file to fragmented MP4 for browser playback.

    Uses ``-c copy`` when the source already uses H.264/AAC (instant remux),
    otherwise re-encodes with libx264 ultrafast.  Accepts an optional ``ss``
    parameter to start from a given timestamp (enables seek-ahead).

    Returns the ``X-Transcode-Session`` header so the frontend can call
    ``/transcode/stop`` when the user closes the player window.
    """
    target = _safe_path(path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    session_id = sid or uuid.uuid4().hex[:12]

    # Kill any existing transcode with this session ID BEFORE spawning
    # a new ffmpeg process.  This is critical on the Pi 5 — running two
    # ffmpeg encodes simultaneously will exhaust RAM/CPU and crash the OS.
    old = _active_transcodes.pop(session_id, None)
    if old and old.returncode is None:
        _log.info("transcode killing previous session=%s pid=%s before re-seek", session_id, old.pid)
        try:
            old.kill()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(old.wait(), timeout=3)
        except Exception:
            pass

    v_codec, a_codec = await _ffprobe_codecs(str(target))

    # Build input args — put -ss before -i for fast input seeking
    input_args: list[str] = []
    if ss > 0:
        input_args += ["-ss", str(ss)]
    input_args += ["-i", str(target)]

    # When seeking, we must re-encode because -c copy with -ss can produce
    # broken output (missing keyframes). Only use copy when starting from 0.
    if ss > 0:
        v_args = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "23"]
        a_args = ["-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "44100"]
    else:
        v_args = ["-c:v", "copy"] if v_codec == "h264" else [
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
        ]
        a_args = ["-c:a", "copy"] if a_codec == "aac" else ["-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "44100"]

    cmd = [
        "ffmpeg", *input_args,
        "-map", "0:v:0", "-map", "0:a:0?",
        *v_args, *a_args,
        "-threads", "2",       # Cap CPU usage — Pi 5 has 4 cores, leave headroom
        "-movflags", "frag_keyframe+empty_moov+default_base_moof",
        "-f", "mp4",
        "-loglevel", "error",
        "pipe:1",
    ]

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        raise HTTPException(
            status_code=500,
            detail="FFmpeg is not installed on this system",
        )
    _active_transcodes[session_id] = proc
    _log.info("transcode started session=%s pid=%s file=%s", session_id, proc.pid, target.name)

    async def _stream():
        assert proc.stdout is not None
        try:
            while True:
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            _cleanup_transcode(session_id, proc)
            try:
                await proc.wait()
            except Exception:
                pass
            _log.info("transcode ended session=%s", session_id)

    return StreamingResponse(
        _stream(),
        media_type="video/mp4",
        headers={
            "Content-Disposition": f'inline; filename="{target.stem}.mp4"',
            "Cache-Control": "no-cache",
        },
    )


@router.post("/transcode/stop")
async def stop_transcode(
    session: str = Query(..., description="Transcode session ID from X-Transcode-Session header"),
):
    """Explicitly stop a running transcode. Called by the frontend when the
    video player window is closed so ffmpeg doesn't keep running."""
    proc = _active_transcodes.pop(session, None)
    if proc is None:
        return {"ok": True, "detail": "session already stopped or unknown"}
    _cleanup_transcode(session, proc)
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except Exception:
        pass
    _log.info("transcode force-stopped session=%s", session)
    return {"ok": True}


@router.post("/transcode/stop-all")
async def stop_all_transcodes():
    """Emergency cleanup — kill every active transcode process."""
    killed = []
    for sid in list(_active_transcodes):
        proc = _active_transcodes.pop(sid, None)
        if proc and proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            killed.append(sid)
    _log.info("transcode stop-all killed %d sessions", len(killed))
    return {"ok": True, "killed": killed}


# --- Thumbnail (for gallery view) ---

@router.get("/thumbnail")
async def get_thumbnail(path: str = Query(..., description="Image file path")):
    """Serve image file directly for thumbnails. Falls back to download."""
    target = _safe_path(path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    ext = target.suffix.lower()
    image_exts = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.svg', '.ico'}
    video_exts = {'.mp4', '.webm', '.mov', '.avi', '.mkv'}
    if ext in image_exts:
        media_map = {
            '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
            '.gif': 'image/gif', '.bmp': 'image/bmp', '.webp': 'image/webp',
            '.svg': 'image/svg+xml', '.ico': 'image/x-icon',
        }
        return FileResponse(path=str(target), media_type=media_map.get(ext, 'application/octet-stream'))
    if ext in video_exts:
        return FileResponse(path=str(target), media_type='video/mp4')
    raise HTTPException(status_code=400, detail="Not a supported media file")


# --- Preview ---

@router.get("/preview")
async def preview_file(path: str = Query(..., description="File to preview")):
    """Return file content for preview (text files, limited size)."""
    target = _safe_path(path)
    if not target.exists():
        raise HTTPException(status_code=404, detail="File not found")
    if not target.is_file():
        raise HTTPException(status_code=400, detail="Not a file")

    size = target.stat().st_size
    ext = target.suffix.lower()

    # Image files — return metadata only; frontend loads via /download
    image_exts = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.svg', '.ico'}
    if ext in image_exts:
        return {
            "type": "image",
            "name": target.name,
            "size": size,
            "url": f"/api/files/download?path={path}",
        }

    # Video files
    video_exts = {'.mp4', '.webm', '.mov', '.avi', '.mkv', '.m4v', '.ogv'}
    if ext in video_exts:
        return {
            "type": "video",
            "name": target.name,
            "size": size,
            "url": f"/api/files/download?path={path}",
        }

    # Audio files
    audio_exts = {'.mp3', '.flac', '.wav', '.ogg', '.m4a', '.aac', '.wma', '.opus'}
    if ext in audio_exts:
        return {
            "type": "audio",
            "name": target.name,
            "size": size,
            "url": f"/api/files/download?path={path}",
        }

    # PDF files
    if ext == '.pdf':
        return {
            "type": "pdf",
            "name": target.name,
            "size": size,
            "url": f"/api/files/download?path={path}",
        }

    # Text files — return content (max 100KB)
    text_exts = {
        '.txt', '.md', '.py', '.js', '.ts', '.tsx', '.jsx', '.json', '.yaml', '.yml',
        '.toml', '.cfg', '.conf', '.ini', '.sh', '.bash', '.zsh', '.css', '.html',
        '.xml', '.csv', '.log', '.env', '.gitignore', '.dockerfile', '.sql',
        '.rs', '.go', '.java', '.c', '.cpp', '.h', '.hpp', '.rb', '.php',
    }
    if ext in text_exts or size < 50_000:
        try:
            async with aiofiles.open(str(target), "r", errors="replace") as f:
                content = await f.read(100_000)
            return {
                "type": "text",
                "name": target.name,
                "size": size,
                "content": content,
                "truncated": size > 100_000,
            }
        except Exception:
            pass

    return {
        "type": "binary",
        "name": target.name,
        "size": size,
    }
