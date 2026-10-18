"""Share paths must be on nasOS storage or a mounted disk, never an empty folder on the SD card."""

from pathlib import Path

import pytest

from app.services import share_paths
from app.services.share_paths import FolderMissing, SharePathError


@pytest.fixture
def fs(tmp_path, monkeypatch):
    """A fake NAS: /srv/nasos/shares and one disk mounted at /mnt/media-disk (device sda1)."""
    monkeypatch.setattr(share_paths, "_host", lambda p: str(tmp_path / p.lstrip("/")))
    monkeypatch.setattr(share_paths.settings, "dev_mode", False)
    monkeypatch.setattr(share_paths, "get_mounted_volumes", lambda: [
        {"name": "sda1", "label": "media-disk", "mountpoint": "/mnt/media-disk", "size_bytes": 10**12},
    ])
    (tmp_path / "srv/nasos/shares/Docs").mkdir(parents=True)
    movies = tmp_path / "mnt/media-disk/MEDIA/Movies"
    movies.mkdir(parents=True)
    (movies / "film.mkv").write_text("x")
    (tmp_path / "mnt/media-disk/Empty").mkdir()
    (tmp_path / "mnt/media-disk/lost+found").mkdir()
    (tmp_path / "mnt/media-disk/.hidden").mkdir()
    # an un-mounted disk's leftover mountpoint folder on the SD card
    (tmp_path / "mnt/sda2/MEDIA").mkdir(parents=True)
    return tmp_path


def test_roots_list_storage_and_mounted_disks(fs):
    roots = share_paths.roots()
    assert [(r["path"], r["kind"]) for r in roots] == [
        ("/srv/nasos/shares", "system"), ("/mnt/media-disk", "disk"),
    ]
    assert roots[1]["name"] == "media-disk" and roots[1]["device"] == "sda1"


def test_folder_on_mounted_disk(fs):
    info = share_paths.check("/mnt/media-disk/MEDIA")
    assert info["error"] is None and info["warning"] is None
    assert info["location"]["device"] == "sda1"
    assert info["item_count"] == 1


def test_mnt_path_without_mounted_disk_is_refused(fs):
    info = share_paths.check("/mnt/sda2/MEDIA")
    assert "No disk is mounted at /mnt/sda2" in info["error"]
    with pytest.raises(SharePathError, match="No disk is mounted"):
        share_paths.validate("/mnt/sda2/MEDIA", create=True)


def test_prefix_of_a_mountpoint_is_not_the_disk(fs):
    # /mnt/media-disk2 must not count as being on /mnt/media-disk
    assert share_paths.check("/mnt/media-disk2/x")["error"]


@pytest.mark.parametrize("path", ["/etc", "/", "/srv/nasos/shares/../../../etc", "/home/nasos"])
def test_system_paths_are_refused(fs, path):
    with pytest.raises(SharePathError, match="must be inside"):
        share_paths.validate(path, create=True)


def test_relative_path_is_refused(fs):
    with pytest.raises(SharePathError, match="full folder path"):
        share_paths.validate("MEDIA", create=True)


def test_empty_folder_warns(fs):
    info = share_paths.check("/mnt/media-disk/Empty")
    assert info["warning"] == "This folder is empty."
    assert share_paths.validate("/mnt/media-disk/Empty", create=False) == "/mnt/media-disk/Empty"


def test_missing_folder_needs_create(fs):
    with pytest.raises(FolderMissing):
        share_paths.validate("/mnt/media-disk/New", create=False)
    assert share_paths.validate("/mnt/media-disk/New/", create=True) == "/mnt/media-disk/New"


def test_list_folder(fs):
    top = share_paths.list_folder(None)
    assert top["path"] is None and len(top["roots"]) == 2

    disk = share_paths.list_folder("/mnt/media-disk")
    assert disk["parent"] is None
    assert [d["name"] for d in disk["dirs"]] == ["Empty", "MEDIA"]  # hidden + lost+found skipped
    assert {d["name"]: d["item_count"] for d in disk["dirs"]} == {"Empty": 0, "MEDIA": 1}

    media = share_paths.list_folder("/mnt/media-disk/MEDIA")
    assert media["parent"] == "/mnt/media-disk"
    assert media["dirs"] == [{"name": "Movies", "path": "/mnt/media-disk/MEDIA/Movies", "item_count": 1}]


def test_list_folder_refuses_outside_paths(fs):
    with pytest.raises(SharePathError):
        share_paths.list_folder("/etc")


# ── API ──────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_api_rejects_unmounted_and_system_paths(auth_client):
    for path in ("/mnt/not-a-disk/MEDIA", "/etc"):
        resp = await auth_client.post("/api/shares", json={"name": "bad", "path": path, "create_folder": True})
        assert resp.status_code == 400, path


@pytest.mark.asyncio
async def test_api_missing_folder_requires_create_flag(auth_client):
    body = {"name": "newone", "path": "/srv/nasos/shares/newone"}
    resp = await auth_client.post("/api/shares", json=body)
    assert resp.status_code == 400
    assert "doesn't exist" in resp.json()["detail"]
    resp = await auth_client.post("/api/shares", json={**body, "create_folder": True})
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_api_list_includes_status(auth_client):
    await auth_client.post("/api/shares", json={"name": "s1", "path": "/srv/nasos/shares/s1", "create_folder": True})
    shares = (await auth_client.get("/api/shares")).json()["shares"]
    status = next(s for s in shares if s["name"] == "s1")["status"]
    assert status["location"]["kind"] == "system"
    assert status["warning"] == "This folder is empty."


@pytest.mark.asyncio
async def test_api_folders_and_check_path(auth_client):
    top = (await auth_client.get("/api/shares/folders")).json()
    assert top["roots"][0]["path"] == "/srv/nasos/shares"
    assert (await auth_client.get("/api/shares/folders", params={"path": "/etc"})).status_code == 400
    check = (await auth_client.get("/api/shares/check-path", params={"path": "/mnt/nope/x"})).json()
    assert "No disk is mounted" in check["error"]


@pytest.mark.asyncio
async def test_api_update_keeps_legacy_path_but_validates_new_one(auth_client):
    resp = await auth_client.post("/api/shares", json={"name": "u1", "path": "/srv/nasos/shares/u1", "create_folder": True})
    sid = resp.json()["id"]
    # unchanged path (even if it were legacy) is not re-validated
    assert (await auth_client.put(f"/api/shares/{sid}", json={"path": "/srv/nasos/shares/u1", "description": "x"})).status_code == 200
    assert (await auth_client.put(f"/api/shares/{sid}", json={"path": "/etc"})).status_code == 400
