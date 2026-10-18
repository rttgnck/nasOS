"""Docker container management service.

On Linux: uses docker SDK or subprocess calls.
On macOS (dev): returns mock data.
"""

import hashlib
import json
import logging
import os
import platform
import re
import socket
import subprocess

_is_linux = platform.system() == "Linux"
_log = logging.getLogger(__name__)

# ── Mock data for dev ──────────────────────────────────────────────

_MOCK_CONTAINERS = [
    {
        "id": "a1b2c3d4e5f6",
        "name": "jellyfin",
        "image": "jellyfin/jellyfin:latest",
        "status": "running",
        "state": "running",
        "ports": {"8096/tcp": 8096},
        "cpu_percent": 2.3,
        "memory_mb": 412,
        "uptime": "3 days ago",
    },
    {
        "id": "b2c3d4e5f6a1",
        "name": "nextcloud",
        "image": "nextcloud:28",
        "status": "running",
        "state": "running",
        "ports": {"80/tcp": 8443},
        "cpu_percent": 1.1,
        "memory_mb": 256,
        "uptime": "5 days ago",
    },
    {
        "id": "c3d4e5f6a1b2",
        "name": "pihole",
        "image": "pihole/pihole:latest",
        "status": "running",
        "state": "running",
        "ports": {"53/tcp": 53, "53/udp": 53, "80/tcp": 8080},
        "cpu_percent": 0.5,
        "memory_mb": 128,
        "uptime": "12 days ago",
    },
    {
        "id": "d4e5f6a1b2c3",
        "name": "transmission",
        "image": "linuxserver/transmission:latest",
        "status": "exited",
        "state": "exited",
        "ports": {"9091/tcp": 9091},
        "cpu_percent": 0,
        "memory_mb": 0,
        "uptime": "2 hours ago",
    },
    {
        "id": "e5f6a1b2c3d4",
        "name": "homeassistant",
        "image": "homeassistant/home-assistant:stable",
        "status": "running",
        "state": "running",
        "ports": {"8123/tcp": 8123},
        "cpu_percent": 3.8,
        "memory_mb": 520,
        "uptime": "1 day ago",
    },
]

# App Store catalog
APP_CATALOG = [
    {
        "id": "jellyfin",
        "name": "Jellyfin",
        "category": "Media",
        "description": "Free media system for streaming movies, TV, and music",
        "icon": "🎬",
        "image": "jellyfin/jellyfin:latest",
        "ports": {"8096/tcp": 8096},
        "volumes": ["/mnt/data/media:/media", "/opt/nasos/config/jellyfin:/config"],
    },
    {
        "id": "plex",
        "name": "Plex",
        "category": "Media",
        "description": "Organize and stream your media collection",
        "icon": "📺",
        "image": "plexinc/pms-docker:latest",
        "ports": {"32400/tcp": 32400},
        "volumes": ["/mnt/data/media:/data", "/opt/nasos/config/plex:/config"],
    },
    {
        "id": "nextcloud",
        "name": "Nextcloud",
        "category": "Cloud",
        "description": "Self-hosted productivity platform and file sync",
        "icon": "☁️",
        "image": "nextcloud:28",
        "ports": {"80/tcp": 8443},
        "volumes": ["/mnt/data/nextcloud:/var/www/html"],
    },
    {
        "id": "immich",
        "name": "Immich",
        "category": "Photos",
        "description": "High performance self-hosted photo and video backup",
        "icon": "📷",
        "image": "ghcr.io/immich-app/immich-server:release",
        "ports": {"2283/tcp": 2283},
        "volumes": ["/mnt/data/photos:/usr/src/app/upload"],
    },
    {
        "id": "pihole",
        "name": "Pi-hole",
        "category": "DNS",
        "description": "Network-wide ad blocking via DNS",
        "icon": "🛡️",
        "image": "pihole/pihole:latest",
        "ports": {"53/tcp": 53, "80/tcp": 8080},
        "volumes": ["/opt/nasos/config/pihole:/etc/pihole"],
    },
    {
        "id": "homeassistant",
        "name": "Home Assistant",
        "category": "Home",
        "description": "Open source home automation platform",
        "icon": "🏠",
        "image": "homeassistant/home-assistant:stable",
        "ports": {"8123/tcp": 8123},
        "volumes": ["/opt/nasos/config/homeassistant:/config"],
    },
    {
        "id": "transmission",
        "name": "Transmission",
        "category": "Download",
        "description": "Lightweight BitTorrent client",
        "icon": "⬇️",
        "image": "linuxserver/transmission:latest",
        "ports": {"9091/tcp": 9091},
        "volumes": ["/mnt/data/downloads:/downloads", "/opt/nasos/config/transmission:/config"],
    },
    {
        "id": "gitea",
        "name": "Gitea",
        "category": "Dev",
        "description": "Lightweight self-hosted Git service",
        "icon": "🐙",
        "image": "gitea/gitea:latest",
        "ports": {"3000/tcp": 3000, "22/tcp": 2222},
        "volumes": ["/opt/nasos/config/gitea:/data"],
    },
    {
        "id": "uptime-kuma",
        "name": "Uptime Kuma",
        "category": "Monitoring",
        "description": "Self-hosted monitoring tool like Uptime Robot",
        "icon": "📈",
        "image": "louislam/uptime-kuma:latest",
        "ports": {"3001/tcp": 3001},
        "volumes": ["/opt/nasos/config/uptime-kuma:/app/data"],
    },
    {
        "id": "vaultwarden",
        "name": "Vaultwarden",
        "category": "Security",
        "description": "Lightweight Bitwarden-compatible password manager",
        "icon": "🔐",
        "image": "vaultwarden/server:latest",
        "ports": {"80/tcp": 8888},
        "volumes": ["/opt/nasos/config/vaultwarden:/data"],
    },
    {
        "id": "samedia",
        "name": "Samedia Media Server",
        "category": "Media",
        "description": "Stream your movies & shows to the Samedia Samsung TV app — direct play, Kodi .nfo support, DTS/TrueHD audio conversion",
        "long_description": (
            "Samedia scans your shares (/srv/nasos/shares) and attached disks (/mnt), read-only, and serves them to the "
            "Samedia app on Samsung TVs. Video is played directly; only DTS/TrueHD audio is "
            "converted on the fly. Watch history and artwork live in /opt/nasos/config/samedia."
        ),
        "icon": "🍿",
        "image": "ghcr.io/rttgnck/samedia-server:latest",
        "ports": {"8097/tcp": 8097},
        "volumes": [
            "/opt/nasos/config/samedia:/config",
            # Same paths inside the container as on the NAS, so folders shown in
            # nasOS (File Manager, Storage) can be typed into Samedia as-is.
            "/srv/nasos/shares:/srv/nasos/shares:ro",
            # rslave: disks hot-plugged under /mnt after the container starts must
            # propagate into it, otherwise they stay invisible until a restart.
            "/mnt:/mnt:ro,rslave",
        ],
        "env": {
            "SAMEDIA_MEDIA_ROOTS": "/srv/nasos/shares:/mnt",
            "SAMEDIA_SERVER_NAME": "{hostname}",
            # Shares are owned by the backend's service user (share-helper mkdir-share)
            "PUID": "{uid}",
            "PGID": "{gid}",
        },
        # theme: the page accepts nasOS theme colors (#theme= hash / postMessage)
        "web_ui": {"port": 8097, "path": "/", "theme": True},
        "firewall_ports": ["8097/tcp"],
        "mdns": {"type": "_samedia._tcp", "name": "Samedia on %h", "txt": ["path=/api/v1/info"]},
        "post_install": "Open the Samedia admin page to choose media folders, then install the Samedia app on your Samsung TV.",
    },
]

# Optional catalog keys (all entries keep working without them):
#   env              dict[str, str]  -> -e KEY=VALUE; values may use {hostname}, {uid}, {gid}
#   web_ui           {"port", "path", "theme"?} -> "Open" button + nasos.webui.* container labels;
#                    theme=True: the page takes nasOS theme colors (see frontend webUi.ts)
#   firewall_ports   ["8097/tcp"]    -> ufw allow on install (failure is a warning only)
#   mdns             {"type", "name", "txt"} -> /etc/avahi/services file while installed
#   post_install     str             -> message shown after a successful install
#   long_description str             -> longer store text


def _parse_ports(raw: str) -> dict[str, int]:
    """Parse `docker ps` port display ("0.0.0.0:8097->8097/tcp, ...") into {"8097/tcp": 8097}."""
    out = {}
    for part in filter(None, (p.strip() for p in raw.split(","))):
        if "->" in part:
            host, cont = part.split("->")
            host_port = host.rsplit(":", 1)[-1]
            if host_port.isdigit():
                out[cont] = int(host_port)
    return out


def _parse_labels(raw: str) -> dict[str, str]:
    """Parse `docker ps` label display ("a=b,c=d") into a dict."""
    out = {}
    for part in filter(None, (p.strip() for p in raw.split(","))):
        key, _, value = part.partition("=")
        out[key] = value
    return out


def _container_web_ui(labels: dict[str, str]) -> str | None:
    """Port + path of the app's web page ("8097/"); the frontend adds the host."""
    port = labels.get("nasos.webui.port", "")
    if not port.isdigit():
        return None
    return f"{port}{labels.get('nasos.webui.path') or '/'}"


def get_containers() -> list[dict]:
    if not _is_linux:
        return _MOCK_CONTAINERS

    try:
        out = subprocess.check_output(["docker", "ps", "-a", "--format", "{{json .}}"], text=True)
        containers = []
        for line in out.strip().splitlines():
            raw = json.loads(line)
            labels = _parse_labels(raw.get("Labels", ""))
            containers.append({
                "id": raw.get("ID", ""),
                "name": raw.get("Names", ""),
                "image": raw.get("Image", ""),
                "status": raw.get("Status", ""),
                "state": raw.get("State", ""),
                "ports": _parse_ports(raw.get("Ports", "")),
                "app_id": labels.get("nasos.app"),
                "web_ui": _container_web_ui(labels),
                "web_ui_theme": labels.get("nasos.webui.theme") == "1",
            })
        return containers
    except (subprocess.CalledProcessError, FileNotFoundError, json.JSONDecodeError):
        return []


_VALID_CONTAINER_REF = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")


def _container_app_id(container_id: str) -> str | None:
    """Catalog app id a container was installed as (its nasos.app label)."""
    try:
        out = subprocess.check_output(
            ["docker", "inspect", "--format", '{{index .Config.Labels "nasos.app"}}', container_id],
            text=True, stderr=subprocess.DEVNULL, timeout=10,
        ).strip()
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return out if out and out != "<no value>" else None


def _on_app_removed(app_id: str | None) -> None:
    """Clean up host-side integration for a removed catalog app.

    Config folders (/opt/nasos/config/<app>) and ufw rules are deliberately kept.
    """
    app = next((a for a in APP_CATALOG if a["id"] == app_id), None)
    if app and app.get("mdns"):
        _remove_mdns(app["id"])


def container_action(container_id: str, action: str) -> dict:
    """Start, stop, restart, or remove a container."""
    if not _VALID_CONTAINER_REF.match(container_id):
        return {"ok": False, "error": "Invalid container ID"}

    if not _is_linux:
        # Mock: toggle state
        for c in _MOCK_CONTAINERS:
            if c["id"] == container_id:
                if action == "start":
                    c["state"] = "running"
                    c["status"] = "running"
                elif action == "stop":
                    c["state"] = "exited"
                    c["status"] = "exited"
                elif action == "restart":
                    c["state"] = "running"
                    c["status"] = "running"
                elif action == "remove":
                    _MOCK_CONTAINERS.remove(c)
                return {"ok": True, "action": action, "container": container_id}
        return {"ok": False, "error": "Container not found"}

    try:
        if action == "remove":
            app_id = _container_app_id(container_id)
            # `docker rm -f` works on every Docker version and also removes running containers
            subprocess.check_call(["docker", "rm", "-f", container_id])
            _on_app_removed(app_id)
        else:
            subprocess.check_call(["docker", action, container_id])
        return {"ok": True, "action": action, "container": container_id}
    except subprocess.CalledProcessError as e:
        return {"ok": False, "error": str(e)}


def get_container_logs(container_id: str, tail: int = 100) -> list[str]:
    """Get the last N log lines from a Docker container."""
    if not _is_linux:
        # Mock log output
        import random
        from datetime import datetime, timedelta

        container = next((c for c in _MOCK_CONTAINERS if c["id"] == container_id), None)
        name = container["name"] if container else "unknown"
        now = datetime.now()
        log_templates = {
            "jellyfin": [
                "[INF] Jellyfin version 10.9.4",
                "[INF] Starting Jellyfin Server",
                "[INF] Startup complete",
                "[INF] Device registered: iPhone-14",
                "[INF] User authenticated: admin",
                "[INF] Scanning media library: /media/movies",
                "[INF] Found 247 items in library",
                "[INF] Stream started: Movie.mkv (direct play)",
                "[INF] Transcoding: TV/Episode.mp4 (h264 -> h264, 1080p)",
                "[WRN] Slow media scan detected (>30s)",
            ],
            "nextcloud": [
                "Apache/2.4 (Debian) configured",
                "OC\\Setup: Configuration file created",
                "[notice] Nextcloud ready",
                "192.168.1.42 - admin [GET /index.php HTTP/1.1] 200",
                "192.168.1.42 - alice [PUT /remote.php/dav HTTP/1.1] 201",
                "OC\\Files: File uploaded: photo.jpg (4.2MB)",
                "OC\\Cron: Background job finished (23ms)",
                "OC\\Preview: Generated thumbnail for document.pdf",
            ],
            "pihole": [
                "FTL started!",
                "Blocking status is enabled",
                "Imported 124,302 domains for blocking",
                "query[A] google.com from 192.168.1.42 -> NODATA",
                "query[AAAA] ads.tracker.com from 192.168.1.10 -> BLOCKED (gravity)",
                "query[A] github.com from 192.168.1.42 -> forwarded to 1.1.1.1",
                "Gravity update: 124,502 domains on blocklist",
                "Rate limit: 192.168.1.100 exceeded 1000 queries/10min",
            ],
        }
        templates = log_templates.get(name, [
            f"[INFO] {name} started",
            f"[INFO] {name} processing request",
            "[DEBUG] Health check passed",
            "[INFO] Connection accepted from 192.168.1.42",
            "[WARN] High memory usage detected",
        ])

        lines = []
        for i in range(min(tail, 50)):
            ts = (now - timedelta(minutes=tail - i)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            msg = random.choice(templates)
            lines.append(f"{ts} {msg}")
        return lines

    try:
        import subprocess
        out = subprocess.check_output(
            ["docker", "logs", "--tail", str(tail), "--timestamps", container_id],
            text=True, stderr=subprocess.STDOUT, timeout=10,
        )
        return out.strip().splitlines()
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        return ["Error: could not retrieve container logs"]


def get_app_catalog() -> list[dict]:
    return APP_CATALOG


_VALID_APP_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
_VALID_FIREWALL_PORT = re.compile(r"^\d{1,5}/(tcp|udp)$")


def _env_placeholders() -> dict[str, str]:
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gid = os.getgid() if hasattr(os, "getgid") else 1000
    # Never hand root to a container just because the backend runs as root
    return {
        "hostname": socket.gethostname().split(".")[0] or "nasOS",
        "uid": str(uid or 1000),
        "gid": str(gid or 1000),
    }


def build_run_cmd(app: dict) -> list[str]:
    """Build the `docker run` argv for a catalog app (pure apart from env placeholders)."""
    cmd = ["docker", "run", "-d", "--name", app["id"], "--restart", "unless-stopped",
           "--label", f"nasos.app={app['id']}"]
    if app.get("web_ui"):
        cmd += ["--label", f"nasos.webui.port={app['web_ui']['port']}",
                "--label", f"nasos.webui.path={app['web_ui'].get('path', '/')}"]
        if app["web_ui"].get("theme"):
            cmd += ["--label", "nasos.webui.theme=1"]
    for container_port, host_port in app["ports"].items():
        proto = container_port.split("/")[1] if "/" in container_port else "tcp"
        cmd += ["-p", f"{host_port}:{container_port.split('/')[0]}/{proto}"]
    for vol in app.get("volumes", []):
        cmd += ["-v", vol]
    env = app.get("env", {})
    placeholders = _env_placeholders() if env else {}
    for key, value in env.items():
        for name, sub in placeholders.items():
            value = value.replace("{" + name + "}", sub)
        cmd += ["-e", f"{key}={value}"]
    # Fingerprint of everything above, so a changed catalog entry shows up as an update
    cmd += ["--label", f"nasos.config={_fingerprint(cmd)}"]
    cmd.append(app["image"])
    return cmd


def _fingerprint(cmd: list[str]) -> str:
    return hashlib.sha256("\0".join(cmd).encode()).hexdigest()[:12]


def config_fingerprint(app: dict) -> str:
    """The nasos.config label a container created from this catalog entry would carry."""
    cmd = build_run_cmd(app)
    return cmd[cmd.index("--label", len(cmd) - 3) + 1].split("=", 1)[1]


def _web_ui_url(app: dict) -> str | None:
    """Port + path of the app's web page; the frontend adds the host it was reached by."""
    web_ui = app.get("web_ui")
    if not web_ui:
        return None
    return f"{web_ui['port']}{web_ui.get('path', '/')}"


def _valid_firewall_port(port: str) -> bool:
    if not _VALID_FIREWALL_PORT.match(port):
        return False
    return 1 <= int(port.split("/")[0]) <= 65535


def _helper(*args: str) -> bool:
    from app.services.share_service import _sudo_helper
    return _sudo_helper(*args)


def _open_firewall(ports: list[str]) -> list[str]:
    """Allow ports in ufw. Returns warnings; never raises (install must not fail on this)."""
    warnings = []
    for port in ports:
        if not _valid_firewall_port(port):
            _log.warning("Refusing invalid firewall port %r", port)
            warnings.append(f"Invalid firewall port {port!r} skipped")
            continue
        if not _helper("ufw-allow", port):
            warnings.append(f"Could not open {port} in the firewall")
    return warnings


def _write_mdns(app: dict) -> list[str]:
    mdns, web_ui = app.get("mdns"), app.get("web_ui")
    if not mdns or not web_ui:
        return []
    ok = _helper("write-app-mdns", app["id"], mdns["type"], str(web_ui["port"]),
                 mdns.get("name", app["name"]), *mdns.get("txt", []))
    return [] if ok else ["Could not advertise the app via mDNS"]


def _remove_mdns(app_id: str) -> None:
    if _is_linux:
        _helper("remove-app-mdns", app_id)


def _docker(cmd: list[str]) -> None:
    """Run a docker command; on failure raise RuntimeError carrying docker's own error text."""
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        lines = [l for l in (proc.stderr or proc.stdout or "").strip().splitlines() if l.strip()]
        detail = lines[-1] if lines else f"exit code {proc.returncode}"
        _log.warning("%s failed: %s", " ".join(cmd[:2]), detail)
        raise RuntimeError(detail.removeprefix("docker: ").removeprefix("Error response from daemon: "))


def _image_present(image: str) -> bool:
    return subprocess.run(
        ["docker", "image", "inspect", image],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ).returncode == 0


def _pull_image(image: str) -> None:
    """Pull the image, falling back to a locally built copy when the registry is unreachable."""
    try:
        _docker(["docker", "pull", image])
    except RuntimeError:
        if not _image_present(image):
            raise
        _log.warning("docker pull %s failed; using the local image", image)


def install_app(app_id: str) -> dict:
    """Install an app from the catalog (docker pull + run)."""
    if not _VALID_APP_ID.match(app_id):
        return {"ok": False, "error": "Invalid app ID"}

    # app_id must exist in the catalog — prevents arbitrary container names
    app = next((a for a in APP_CATALOG if a["id"] == app_id), None)
    if not app:
        return {"ok": False, "error": "App not found in catalog"}

    result = {"ok": True, "app": app_id, "web_ui": _web_ui_url(app),
              "post_install": app.get("post_install")}

    if not _is_linux:
        # Mock install
        labels = {"nasos.app": app_id, "nasos.config": config_fingerprint(app)}
        if app.get("web_ui"):
            labels["nasos.webui.port"] = str(app["web_ui"]["port"])
            labels["nasos.webui.path"] = app["web_ui"].get("path", "/")
            if app["web_ui"].get("theme"):
                labels["nasos.webui.theme"] = "1"
        _MOCK_CONTAINERS.append({
            "id": f"new_{app_id[:8]}",
            "name": app_id,
            "image": app["image"],
            "status": "running",
            "state": "running",
            "ports": app["ports"],
            "labels": labels,
            "app_id": app_id,
            "web_ui": _container_web_ui(labels),
            "web_ui_theme": labels.get("nasos.webui.theme") == "1",
            "cpu_percent": 0,
            "memory_mb": 0,
            "uptime": "just now",
        })
        return result

    try:
        _pull_image(app["image"])
        _docker(build_run_cmd(app))
    except (RuntimeError, FileNotFoundError) as e:
        return {"ok": False, "error": str(e)}

    _mark_current(app_id)
    warnings = _open_firewall(app.get("firewall_ports", [])) + _write_mdns(app)
    if warnings:
        result["warnings"] = warnings
    return result


# ── App updates ─────────────────────────────────────────────────────
#
# An installed catalog app needs an update when either
#   - its image tag now points at a newer image than the container runs, or
#   - its catalog entry changed (ports, folders, env...): the container's nasos.config
#     label no longer matches config_fingerprint(app).
# Checks pull the image (cheap when nothing changed) so "Update" is quick afterwards.
# Results are cached in <data_dir>/app-updates.json for the UI and notifications.

def _updates_file():
    from app.core.config import settings
    return settings.data_dir / "app-updates.json"


def _load_updates() -> dict:
    try:
        return json.loads(_updates_file().read_text())
    except (OSError, ValueError):
        return {"checked_at": None, "apps": {}}


def _save_updates(data: dict) -> None:
    try:
        f = _updates_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(data, indent=2))
    except OSError as e:
        _log.warning("Could not save app update status: %s", e)


def _mark_current(app_id: str) -> None:
    data = _load_updates()
    if app_id in data.get("apps", {}):
        data["apps"][app_id].update({"image_update": False, "config_update": False, "update_available": False})
        _save_updates(data)


def get_app_updates() -> dict:
    """Last check result (no network): {"checked_at", "apps": {app_id: {...}}}."""
    return _load_updates()


def _installed_catalog_apps() -> list[tuple[dict, dict]]:
    """(catalog app, container) for each installed catalog app (matched by container name)."""
    by_name = {c["name"]: c for c in get_containers()}
    return [(a, by_name[a["id"]]) for a in APP_CATALOG if a["id"] in by_name]


def _inspect(container: str) -> tuple[str, str | None]:
    """(image id the container runs, its nasos.config label or None)."""
    out = subprocess.check_output(
        ["docker", "inspect", "--format", '{{.Image}}|{{index .Config.Labels "nasos.config"}}', container],
        text=True, stderr=subprocess.DEVNULL, timeout=15,
    ).strip()
    image_id, _, label = out.partition("|")
    return image_id, (label if label and label != "<no value>" else None)


def _image_id(image: str) -> str | None:
    try:
        return subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image],
            text=True, stderr=subprocess.DEVNULL, timeout=15,
        ).strip() or None
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        return None


def check_app_updates() -> dict:
    """Check every installed catalog app for a newer image or changed settings."""
    from datetime import datetime, timezone
    apps: dict[str, dict] = {}
    for app, container in _installed_catalog_apps():
        entry = {"name": app["name"], "image_update": False, "config_update": False, "error": None}
        if not _is_linux:
            # Dev: no registry — only settings changes can be detected
            entry["config_update"] = container.get("labels", {}).get("nasos.config") != config_fingerprint(app)
        else:
            try:
                running_image, label = _inspect(app["id"])
                entry["config_update"] = label != config_fingerprint(app)
                try:
                    _docker(["docker", "pull", app["image"]])
                except RuntimeError as e:
                    entry["error"] = f"Couldn't check for a new version: {e}"
                latest = _image_id(app["image"])
                entry["image_update"] = bool(latest and running_image and latest != running_image)
            except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired) as e:
                entry["error"] = f"Couldn't inspect the container: {e}"
        entry["update_available"] = entry["image_update"] or entry["config_update"]
        apps[app["id"]] = entry
    data = {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "apps": apps}
    _save_updates(data)
    return data


def update_app(app_id: str) -> dict:
    """Recreate an installed catalog app from the latest image and catalog settings.

    The old container is renamed and kept until the new one is running, and restored if
    the new one fails to start. Config folders are bind mounts, so settings carry over.
    """
    if not _VALID_APP_ID.match(app_id):
        return {"ok": False, "error": "Invalid app ID"}
    app = next((a for a in APP_CATALOG if a["id"] == app_id), None)
    if not app:
        return {"ok": False, "error": "App not found in catalog"}

    result = {"ok": True, "app": app_id, "web_ui": _web_ui_url(app)}

    if not _is_linux:
        for c in _MOCK_CONTAINERS:
            if c["name"] == app_id:
                c.setdefault("labels", {})["nasos.config"] = config_fingerprint(app)
                break
        else:
            return {"ok": False, "error": f"{app['name']} is not installed"}
        _mark_current(app_id)
        return result

    old = f"{app_id}-nasos-previous"
    try:
        old_image, _ = _inspect(app_id)
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        return {"ok": False, "error": f"{app['name']} is not installed"}

    try:
        _pull_image(app["image"])
    except (RuntimeError, FileNotFoundError) as e:
        return {"ok": False, "error": str(e)}

    subprocess.run(["docker", "rm", "-f", old], capture_output=True)  # leftover from a failed update
    try:
        _docker(["docker", "stop", app_id])
        _docker(["docker", "rename", app_id, old])
    except RuntimeError as e:
        subprocess.run(["docker", "start", app_id], capture_output=True)
        return {"ok": False, "error": f"Couldn't stop the running app: {e}"}

    try:
        _docker(build_run_cmd(app))
    except (RuntimeError, FileNotFoundError) as e:
        # Put the previous version back
        subprocess.run(["docker", "rm", "-f", app_id], capture_output=True)
        subprocess.run(["docker", "rename", old, app_id], capture_output=True)
        subprocess.run(["docker", "start", app_id], capture_output=True)
        return {"ok": False, "error": f"Update failed, previous version restored: {e}"}

    subprocess.run(["docker", "rm", "-f", old], capture_output=True)
    if old_image and old_image != _image_id(app["image"]):
        # Free the space of the replaced image if nothing else uses it
        subprocess.run(["docker", "image", "rm", old_image], capture_output=True)

    _mark_current(app_id)
    warnings = _open_firewall(app.get("firewall_ports", [])) + _write_mdns(app)
    if warnings:
        result["warnings"] = warnings
    return result

