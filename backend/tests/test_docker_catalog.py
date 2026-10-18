"""Tests for the Docker App Store catalog and docker run argument building."""

import pytest

from app.services import docker_service
from app.services.docker_service import (
    APP_CATALOG,
    _VALID_APP_ID,
    _parse_labels,
    _parse_ports,
    _valid_firewall_port,
    build_run_cmd,
)


def _app(app_id: str) -> dict:
    return next(a for a in APP_CATALOG if a["id"] == app_id)


@pytest.mark.parametrize("app", APP_CATALOG, ids=lambda a: a["id"])
def test_catalog_entry_has_required_keys(app):
    for key in ("id", "name", "category", "image", "ports", "volumes"):
        assert key in app, f"{app.get('id')} missing {key}"
    assert _VALID_APP_ID.match(app["id"])


def test_catalog_ids_unique():
    ids = [a["id"] for a in APP_CATALOG]
    assert len(ids) == len(set(ids))


def test_build_run_cmd_samedia():
    cmd = build_run_cmd(_app("samedia"))
    expected_in_order = [
        "-p", "8097:8097/tcp",
        "-v", "/opt/nasos/config/samedia:/config",
        "-v", "/srv/nasos/shares:/srv/nasos/shares:ro",
        "-v", "/mnt:/mnt:ro,rslave",
        "-e", "SAMEDIA_MEDIA_ROOTS=/srv/nasos/shares:/mnt",
    ]
    pos = -1
    for item in expected_in_order:
        pos = cmd.index(item, pos + 1)
    assert cmd[-1] == "ghcr.io/rttgnck/samedia-server:latest"
    assert "nasos.app=samedia" in cmd
    assert "nasos.webui.port=8097" in cmd
    assert "nasos.webui.path=/" in cmd
    assert "nasos.webui.theme=1" in cmd


def test_build_run_cmd_expands_placeholders(monkeypatch):
    monkeypatch.setattr(docker_service.socket, "gethostname", lambda: "mynas.local")
    cmd = build_run_cmd(_app("samedia"))
    env = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-e"]
    assert "SAMEDIA_SERVER_NAME=mynas" in env
    assert not any("{" in e for e in env)
    puid = next(e for e in env if e.startswith("PUID="))
    assert puid != "PUID=0"


def test_build_run_cmd_pihole_keeps_protocol():
    cmd = build_run_cmd(_app("pihole"))
    assert "53:53/tcp" in cmd
    assert "8080:80/tcp" in cmd
    assert cmd[-1] == "pihole/pihole:latest"


def test_build_run_cmd_without_optional_keys():
    cmd = build_run_cmd(_app("gitea"))
    assert "-e" not in cmd
    assert not any(a.startswith("nasos.webui") for a in cmd)
    assert "2222:22/tcp" in cmd


def test_parse_ports():
    assert _parse_ports("0.0.0.0:8097->8097/tcp, :::8097->8097/tcp") == {"8097/tcp": 8097}
    assert _parse_ports("") == {}
    assert _parse_ports("8097/tcp") == {}  # exposed but not published
    assert _parse_ports("0.0.0.0:53->53/udp, 0.0.0.0:53->53/tcp") == {"53/udp": 53, "53/tcp": 53}


def test_parse_labels():
    assert _parse_labels("nasos.app=samedia,nasos.webui.port=8097,nasos.webui.path=/") == {
        "nasos.app": "samedia",
        "nasos.webui.port": "8097",
        "nasos.webui.path": "/",
    }
    assert _parse_labels("") == {}


@pytest.mark.parametrize("port", ["8097; rm -rf /", "99999/tcp", "0/tcp", "8097", "8097/icmp", "/tcp"])
def test_firewall_port_validator_rejects(port):
    assert not _valid_firewall_port(port)


@pytest.mark.parametrize("port", ["8097/tcp", "53/udp", "65535/tcp"])
def test_firewall_port_validator_accepts(port):
    assert _valid_firewall_port(port)


def test_open_firewall_skips_invalid_and_never_raises(monkeypatch):
    calls = []
    monkeypatch.setattr(docker_service, "_helper", lambda *a: calls.append(a) or False)
    warnings = docker_service._open_firewall(["8097/tcp", "8097; rm -rf /"])
    assert calls == [("ufw-allow", "8097/tcp")]
    assert len(warnings) == 2


def test_mock_install_samedia(monkeypatch):
    monkeypatch.setattr(docker_service, "_is_linux", False)
    monkeypatch.setattr(docker_service, "_MOCK_CONTAINERS", [])
    result = docker_service.install_app("samedia")
    assert result["ok"]
    assert result["web_ui"] == "8097/"
    assert result["post_install"]
    container = docker_service.get_containers()[0]
    assert container["name"] == "samedia"
    assert container["web_ui"] == "8097/"
    assert container["web_ui_theme"] is True


def test_install_rejects_unknown_and_invalid():
    assert not docker_service.install_app("not-in-catalog")["ok"]
    assert not docker_service.install_app("../etc")["ok"]


def test_container_action_rejects_flag_like_ids():
    assert not docker_service.container_action("--help", "remove")["ok"]


def test_linux_install_flow(monkeypatch):
    """install_app pulls, runs build_run_cmd, then opens the firewall and writes mDNS."""
    calls = []
    monkeypatch.setattr(docker_service, "_is_linux", True)
    monkeypatch.setattr(docker_service, "_docker", lambda cmd: calls.append(cmd))
    monkeypatch.setattr(docker_service, "_helper", lambda *a: calls.append(list(a)) or True)
    result = docker_service.install_app("samedia")
    assert result["ok"] and "warnings" not in result
    assert calls[0] == ["docker", "pull", "ghcr.io/rttgnck/samedia-server:latest"]
    assert calls[1][:2] == ["docker", "run"]
    assert ["ufw-allow", "8097/tcp"] in calls
    assert calls[-1][:2] == ["write-app-mdns", "samedia"]


def test_linux_install_firewall_failure_is_warning(monkeypatch):
    monkeypatch.setattr(docker_service, "_is_linux", True)
    monkeypatch.setattr(docker_service, "_docker", lambda cmd: None)
    monkeypatch.setattr(docker_service, "_helper", lambda *a: False)
    result = docker_service.install_app("samedia")
    assert result["ok"]
    assert result["warnings"]


def test_linux_remove_cleans_up_mdns(monkeypatch):
    calls = []
    monkeypatch.setattr(docker_service, "_is_linux", True)
    monkeypatch.setattr(docker_service, "_container_app_id", lambda cid: "samedia")
    monkeypatch.setattr(docker_service.subprocess, "check_call", lambda cmd: calls.append(cmd))
    monkeypatch.setattr(docker_service, "_helper", lambda *a: calls.append(list(a)) or True)
    assert docker_service.container_action("abc123", "remove")["ok"]
    assert calls == [["docker", "rm", "-f", "abc123"], ["remove-app-mdns", "samedia"]]


def test_linux_install_uses_local_image_when_pull_fails(monkeypatch):
    calls = []

    def fake_docker(cmd):
        calls.append(cmd)
        if cmd[:2] == ["docker", "pull"]:
            raise RuntimeError("denied")

    monkeypatch.setattr(docker_service, "_is_linux", True)
    monkeypatch.setattr(docker_service, "_docker", fake_docker)
    monkeypatch.setattr(docker_service, "_image_present", lambda image: True)
    monkeypatch.setattr(docker_service, "_helper", lambda *a: True)
    assert docker_service.install_app("samedia")["ok"]
    assert calls[1][:2] == ["docker", "run"]


def test_linux_install_fails_when_pull_fails_and_no_local_image(monkeypatch):
    def fake_docker(cmd):
        raise RuntimeError("pull access denied")

    monkeypatch.setattr(docker_service, "_is_linux", True)
    monkeypatch.setattr(docker_service, "_docker", fake_docker)
    monkeypatch.setattr(docker_service, "_image_present", lambda image: False)
    result = docker_service.install_app("samedia")
    assert not result["ok"]
    assert result["error"] == "pull access denied"


def test_docker_error_carries_stderr(monkeypatch):
    class Proc:
        returncode = 125
        stdout = ""
        stderr = ("Unable to find image\n"
                  "docker: Error response from daemon: Conflict. The container name \"/samedia\" is already in use.\n")

    monkeypatch.setattr(docker_service.subprocess, "run", lambda *a, **k: Proc())
    with pytest.raises(RuntimeError, match=r'^Conflict\. The container name "/samedia" is already in use\.$'):
        docker_service._docker(["docker", "run", "x"])


# ── App updates ──────────────────────────────────────────────────────

def test_config_fingerprint_label_tracks_catalog_changes():
    app = dict(_app("samedia"))
    cmd = build_run_cmd(app)
    assert f"nasos.config={docker_service.config_fingerprint(app)}" in cmd
    assert cmd[-1] == app["image"]
    changed = {**app, "volumes": app["volumes"] + ["/extra:/extra:ro"]}
    assert docker_service.config_fingerprint(changed) != docker_service.config_fingerprint(app)


@pytest.fixture
def linux_docker(monkeypatch, tmp_path):
    """Fake Linux docker: samedia installed, running image 'sha:old' with an old config label."""
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(docker_service, "_is_linux", True)
    state = {"label": "oldconfig", "running": "sha:old", "latest": "sha:new", "pull_fails": False, "run_fails": False}
    calls = []
    monkeypatch.setattr(docker_service, "get_containers", lambda: [{"name": "samedia", "id": "abc"}])
    monkeypatch.setattr(docker_service, "_inspect", lambda c: (state["running"], state["label"]))
    monkeypatch.setattr(docker_service, "_image_id", lambda image: state["latest"])
    monkeypatch.setattr(docker_service, "_helper", lambda *a: True)

    def fake_docker(cmd):
        calls.append(cmd[:3])
        if cmd[:2] == ["docker", "pull"] and state["pull_fails"]:
            raise RuntimeError("pull access denied")
        if cmd[:2] == ["docker", "run"] and state["run_fails"]:
            raise RuntimeError("port is already allocated")

    class Done:
        returncode = 0
    monkeypatch.setattr(docker_service, "_docker", fake_docker)
    monkeypatch.setattr(docker_service.subprocess, "run", lambda cmd, **k: calls.append(cmd[:3]) or Done())
    monkeypatch.setattr(docker_service, "_image_present", lambda image: True)
    return state, calls


def test_check_detects_new_image_and_changed_settings(linux_docker):
    state, _ = linux_docker
    entry = docker_service.check_app_updates()["apps"]["samedia"]
    assert entry["image_update"] and entry["config_update"] and entry["update_available"]
    assert docker_service.get_app_updates()["apps"]["samedia"]["update_available"]  # cached

    state.update(running="sha:new", label=docker_service.config_fingerprint(_app("samedia")))
    entry = docker_service.check_app_updates()["apps"]["samedia"]
    assert not entry["update_available"]


def test_check_reports_pull_failure_but_still_checks_settings(linux_docker):
    state, _ = linux_docker
    state.update(pull_fails=True, latest="sha:old")
    entry = docker_service.check_app_updates()["apps"]["samedia"]
    assert "pull access denied" in entry["error"]
    assert entry["config_update"] and not entry["image_update"]


def test_update_replaces_container_and_keeps_previous_until_running(linux_docker):
    _, calls = linux_docker
    docker_service.check_app_updates()
    calls.clear()
    result = docker_service.update_app("samedia")
    assert result["ok"]
    seq = [c for c in calls if c[1] in ("stop", "rename", "run", "rm")]
    assert seq[:4] == [
        ["docker", "rm", "-f"],                      # leftover from an earlier failed update
        ["docker", "stop", "samedia"],
        ["docker", "rename", "samedia"],
        ["docker", "run", "-d"],
    ]
    assert ["docker", "rm", "-f"] in seq[4:]          # previous container removed after success
    assert not docker_service.get_app_updates()["apps"]["samedia"]["update_available"]


def test_failed_update_restores_previous_version(linux_docker):
    state, calls = linux_docker
    state["run_fails"] = True
    result = docker_service.update_app("samedia")
    assert not result["ok"]
    assert "previous version restored" in result["error"]
    tail = calls[-3:]
    assert tail == [["docker", "rm", "-f"], ["docker", "rename", "samedia-nasos-previous"], ["docker", "start", "samedia"]]


def test_update_rejects_unknown_and_uninstalled(monkeypatch):
    assert not docker_service.update_app("../x")["ok"]
    assert not docker_service.update_app("not-in-catalog")["ok"]
    monkeypatch.setattr(docker_service, "_is_linux", False)
    monkeypatch.setattr(docker_service, "_MOCK_CONTAINERS", [])
    assert "not installed" in docker_service.update_app("samedia")["error"]


def test_dev_mode_settings_update_flow(monkeypatch, tmp_path):
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(docker_service, "_is_linux", False)
    monkeypatch.setattr(docker_service, "_MOCK_CONTAINERS", [{"id": "x", "name": "samedia", "labels": {}}])
    assert docker_service.check_app_updates()["apps"]["samedia"]["config_update"]
    assert docker_service.update_app("samedia")["ok"]
    assert not docker_service.check_app_updates()["apps"]["samedia"]["update_available"]
