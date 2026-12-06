"""File Manager delete: errors are reported, permission problems can be retried as administrator."""

import os
import stat

import pytest

from app.api import files


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "BROWSE_ROOT", tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.txt").write_text("a")
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "owned-by-root.txt").write_text("x")
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)        # can't remove entries -> PermissionError
    yield tmp_path
    locked.chmod(stat.S_IRWXU)


@pytest.mark.asyncio
async def test_delete_reports_permission_problems(auth_client, root):
    resp = await auth_client.post("/api/files/delete", json={"paths": ["docs/a.txt", "locked/owned-by-root.txt", "nope"]})
    data = resp.json()
    assert data["deleted"] == ["docs/a.txt"]
    errors = {e["path"]: e for e in data["errors"]}
    assert errors["locked/owned-by-root.txt"]["needs_admin"] is True
    assert errors["nope"] == {"path": "nope", "error": "Not found", "needs_admin": False}
    assert not (root / "docs" / "a.txt").exists()


@pytest.mark.asyncio
async def test_delete_refuses_the_root_itself(auth_client, root):
    data = (await auth_client.post("/api/files/delete", json={"paths": [""]})).json()
    assert data["deleted"] == [] and "can't be deleted" in data["errors"][0]["error"]
    assert root.exists()


@pytest.mark.asyncio
async def test_delete_refuses_traversal(auth_client, root):
    resp = await auth_client.post("/api/files/delete", json={"paths": ["../outside"]})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_admin_delete_needs_the_right_password(auth_client, root):
    resp = await auth_client.post("/api/files/delete-admin", json={"paths": ["docs"], "password": "wrong"})
    assert resp.status_code == 403
    assert resp.json()["detail"] == "Wrong password"
    assert (root / "docs").exists()


@pytest.mark.asyncio
async def test_admin_delete_only_for_administrators(client, root):
    # alice is not in the sudo group
    token = (await client.post("/api/auth/login", json={"username": "alice", "password": "alice123"})).json()
    client.headers["Authorization"] = f"Bearer {token['access_token']}"
    resp = await client.post("/api/files/delete-admin", json={"paths": ["docs"], "password": "alice123"})
    assert resp.status_code == 403
    assert "administrators" in resp.json()["detail"]
    assert (root / "docs").exists()


@pytest.mark.asyncio
async def test_admin_delete_with_password(auth_client, root):
    data = (await auth_client.post("/api/files/delete-admin",
                                   json={"paths": ["docs"], "password": "admin123"})).json()
    assert data == {"deleted": ["docs"], "errors": []}
    assert not (root / "docs").exists()
