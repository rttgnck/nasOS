import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.services import share_paths
from app.services.share_paths import FolderMissing, SharePathError
from app.services.share_service import (
    create_share,
    delete_share,
    get_share,
    list_shares,
    list_shares_with_usage,
    toggle_share,
    update_share,
)

router = APIRouter(prefix="/api/shares", tags=["shares"])


class ShareCreate(BaseModel):
    name: str
    path: str
    protocol: str = "smb"
    read_only: bool = False
    guest_access: bool = False
    description: str = ""
    allowed_users: str = ""
    allowed_hosts: str = ""
    # Create the folder if it doesn't exist (otherwise a missing folder is an error)
    create_folder: bool = False


class ShareUpdate(BaseModel):
    name: str | None = None
    path: str | None = None
    protocol: str | None = None
    enabled: bool | None = None
    read_only: bool | None = None
    guest_access: bool | None = None
    description: str | None = None
    allowed_users: str | None = None
    allowed_hosts: str | None = None
    create_folder: bool = False


def _checked_path(path: str, create: bool) -> str:
    """Validate a share path for create/update; 400 with a user-facing message if unusable."""
    try:
        norm = share_paths.validate(path, create=create)
    except FolderMissing as e:
        raise HTTPException(status_code=400, detail=f"{e} Choose another folder or let nasOS create it.")
    except SharePathError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if create and settings.dev_mode:
        # On the Pi the share service creates it (owned by the share user); emulate in dev
        Path(share_paths._host(norm)).mkdir(parents=True, exist_ok=True)
    return norm


async def _with_status(shares: list[dict]) -> list[dict]:
    """Attach where each share's folder is and anything wrong with it (disk not mounted, empty...)."""
    def annotate():
        all_roots = share_paths.roots()
        for share in shares:
            share["status"] = share_paths.check(share["path"], all_roots)
        return shares
    return await asyncio.to_thread(annotate)


@router.get("")
async def get_shares(db: AsyncSession = Depends(get_db)):
    """List all configured shares."""
    shares = await list_shares(db)
    return {"shares": await _with_status(shares)}


@router.get("/folders")
async def browse_folders(path: str = Query("", description="Folder to list; empty for the top-level locations")):
    """Folder picker for shares: nasOS storage + mounted disks, and the folders inside them."""
    try:
        return await asyncio.to_thread(share_paths.list_folder, path or None)
    except FolderMissing as e:
        raise HTTPException(status_code=404, detail=str(e))
    except SharePathError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/check-path")
async def check_share_path(path: str = Query(...)):
    """Where a typed path is and whether it can be shared (for live feedback in the share form)."""
    return await asyncio.to_thread(share_paths.check, path)


@router.get("/usage")
async def get_shares_usage(db: AsyncSession = Depends(get_db)):
    """List all shares with disk usage statistics."""
    shares = await list_shares_with_usage(db)
    return {"shares": shares}


@router.get("/{share_id}")
async def get_share_by_id(share_id: int, db: AsyncSession = Depends(get_db)):
    """Get a single share by ID."""
    share = await get_share(db, share_id)
    if not share:
        raise HTTPException(status_code=404, detail="Share not found")
    return share


@router.post("")
async def create_new_share(body: ShareCreate, db: AsyncSession = Depends(get_db)):
    """Create a new share."""
    data = body.model_dump(exclude={"create_folder"})
    data["path"] = _checked_path(body.path, body.create_folder)
    share = await create_share(db, data)
    return share


@router.put("/{share_id}")
async def update_existing_share(share_id: int, body: ShareUpdate, db: AsyncSession = Depends(get_db)):
    """Update an existing share."""
    data = body.model_dump(exclude_none=True, exclude={"create_folder"})
    if "path" in data:
        current = await get_share(db, share_id)
        if not current:
            raise HTTPException(status_code=404, detail="Share not found")
        # Only a changed path is validated, so older shares keep working until edited
        if data["path"] != current["path"]:
            data["path"] = _checked_path(data["path"], body.create_folder)
    share = await update_share(db, share_id, data)
    if not share:
        raise HTTPException(status_code=404, detail="Share not found")
    return share


@router.delete("/{share_id}")
async def delete_existing_share(share_id: int, db: AsyncSession = Depends(get_db)):
    """Delete a share."""
    ok = await delete_share(db, share_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Share not found")
    return {"ok": True}


@router.post("/{share_id}/toggle")
async def toggle_share_enabled(share_id: int, db: AsyncSession = Depends(get_db)):
    """Enable or disable a share."""
    share = await toggle_share(db, share_id)
    if not share:
        raise HTTPException(status_code=404, detail="Share not found")
    return share
