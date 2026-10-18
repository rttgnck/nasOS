import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.docker_service import (
    check_app_updates,
    container_action,
    get_app_catalog,
    get_container_logs,
    get_app_updates,
    get_containers,
    install_app,
    update_app,
)

router = APIRouter(prefix="/api/docker", tags=["docker"])


class ContainerAction(BaseModel):
    action: str  # start, stop, restart, remove


@router.get("/containers")
async def list_containers():
    """List all Docker containers."""
    return {"containers": get_containers()}


@router.post("/containers/{container_id}")
async def perform_action(container_id: str, body: ContainerAction):
    """Start, stop, restart, or remove a container."""
    if body.action not in ("start", "stop", "restart", "remove"):
        raise HTTPException(status_code=400, detail="Invalid action")
    result = await asyncio.to_thread(container_action, container_id, body.action)
    if not result.get("ok"):
        raise HTTPException(status_code=500, detail=result.get("error"))
    return result


@router.get("/containers/{container_id}/logs")
async def container_logs(container_id: str, tail: int = 100):
    """Get the last N log lines from a container."""
    lines = get_container_logs(container_id, tail)
    return {"logs": lines, "container_id": container_id}


@router.get("/catalog")
async def app_catalog():
    """Get the app store catalog."""
    return {"apps": get_app_catalog()}


@router.post("/install/{app_id}")
async def install(app_id: str):
    """Install an app from the catalog."""
    # docker pull can take minutes on a Pi — keep it off the event loop
    result = await asyncio.to_thread(install_app, app_id)
    if not result.get("ok"):
        raise HTTPException(status_code=500, detail=result.get("error"))
    return result


@router.get("/updates")
async def app_updates():
    """Last App Store update check (cached; no network)."""
    return get_app_updates()


@router.post("/updates/check")
async def check_updates():
    """Check installed apps for new versions or changed settings now (pulls images)."""
    return await asyncio.to_thread(check_app_updates)


@router.post("/update/{app_id}")
async def update(app_id: str):
    """Update an installed app to the latest image and catalog settings; its data is kept."""
    result = await asyncio.to_thread(update_app, app_id)
    if not result.get("ok"):
        raise HTTPException(status_code=500, detail=result.get("error"))
    return result

