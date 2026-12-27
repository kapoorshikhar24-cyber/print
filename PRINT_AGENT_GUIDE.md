# PrintFlow Express — Remote Print Agent & Self-Deactivation Guide

This document explains how [print_agent.py](print_agent.py) connects to the internet, loads the shop admin's configuration, checks whether the admin ID is still **active** in Super Admin, and **safely deletes itself** if the admin account has been deactivated, rejected, or deleted.

---

## 1. User Configuration (`agent_config.json`)

Place an optional `agent_config.json` next to `print_agent.py` (or pass values via CLI flags / environment variables):

```json
{
  "server": "https://your-app.vercel.app",
  "admin_id": "north_admin",
  "printer": "HP Laser 103 107 108",
  "name": "Counter-1-PC",
  "key": "",
  "interval": 2.0,
  "check_interval": 60.0,
  "self_delete": true
}
```

### Loading User Configuration

```python
def load_agent_config(config_path: Path = CONFIG_FILE) -> dict:
    """Load local user configuration from agent_config.json (if present)."""
    defaults = {
        "server": os.environ.get("PRINTFLOW_SERVER", ""),
        "admin_id": os.environ.get("PRINTFLOW_ADMIN_ID", ""),
        "printer": os.environ.get("PRINTFLOW_PRINTER", ""),
        "name": os.environ.get("PRINTFLOW_AGENT_NAME", socket.gethostname()),
        "key": os.environ.get("PRINTFLOW_AGENT_KEY", ""),
        "interval": float(os.environ.get("PRINTFLOW_POLL_INTERVAL", "2.0")),
        "check_interval": float(os.environ.get("PRINTFLOW_CHECK_INTERVAL", "60.0")),
        "self_delete": True,
    }
    if config_path.is_file():
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                defaults.update(data)
        except Exception as exc:
            print(f"[print-agent] Warning: could not parse {config_path.name}: {exc}")
    return defaults
```

---

## 2. Checking Internet Connectivity

Before checking the admin status, the agent verifies whether the PC is online (or can reach the configured PrintFlow server on a LAN):

```python
def has_internet(server_url: str = "", timeout: float = 4.0) -> bool:
    """Return True if the machine has internet connectivity (or can reach the server)."""
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            pass
    if server_url:
        try:
            parsed = urllib.parse.urlparse(server_url)
            host = parsed.hostname
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if host:
                with socket.create_connection((host, port), timeout=timeout):
                    return True
        except OSError:
            pass
    return False
```

---

## 3. Checking Admin ID Status (Client + Server)

### Client Side (`print_agent.py`)

```python
def check_admin_active(server_url: str, admin_id: str, key: str = "") -> dict:
    """Query the server to confirm whether `admin_id` is still active.

    Never signals uninstall on network failures, timeouts, or 5xx errors.
    """
    if not admin_id:
        return {"checked": False, "should_uninstall": False, "reason": "No admin_id configured."}

    qs = urllib.parse.urlencode({"username": admin_id})
    url = f"{server_url.rstrip('/')}/api/agent/admin-status?{qs}"
    try:
        data = _get_json(url, key=key, timeout=12.0)
        return {
            "checked": True,
            "is_active": bool(data.get("is_active", True)),
            "approval_status": data.get("approval_status", "approved"),
            "should_uninstall": bool(data.get("should_uninstall", False)),
            "reason": str(data.get("reason") or ""),
        }
    except urllib.error.HTTPError as exc:
        return {"checked": False, "should_uninstall": False, "reason": f"HTTP {exc.code}: {exc.reason}"}
    except Exception as exc:
        return {"checked": False, "should_uninstall": False, "reason": str(exc)}
```

### Server Side (`routes/saas_routes.py`)

Endpoint: `GET /api/agent/admin-status?username=<admin_id>`

Response JSON example when deactivated:
```json
{
  "ok": true,
  "username": "north_admin",
  "exists": true,
  "is_active": false,
  "approval_status": "approved",
  "should_uninstall": true,
  "reason": "Admin account has been deactivated by Super Admin."
}
```

`should_uninstall` is set to **`true` ONLY** when the server definitively confirms the admin is:
- **Deactivated** by Super Admin (`is_active == 0`),
- **Rejected** (`approval_status == "rejected"`), or
- **Deleted** (removed from `saas_users` and not the root Super Admin).

It is **never** `true` when offline, during a timeout, or on a temporary server error.

---

## 4. Self-Deletion Code (Windows & Linux/macOS)

On Windows, a running `.py` or `.exe` file can be locked by the OS while executing. The agent cleans up local config/temp files and spawns a tiny detached batch file that waits 2 seconds for the process to exit, deletes the agent binary/script, and deletes itself:

```python
def self_delete_agent(config_path: Path = CONFIG_FILE) -> None:
    """Remove local agent configuration/temp files and delete this agent script/executable."""
    target = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()

    for path in (config_path, BASE_DIR / "agent_temp"):
        try:
            if path.is_file():
                path.unlink(missing_ok=True)
            elif path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass

    if os.name == "nt":
        bat_path = Path(tempfile.gettempdir()) / f"pf_cleanup_{os.getpid()}.bat"
        bat_content = (
            "@echo off\r\n"
            "timeout /t 2 /nobreak >nul\r\n"
            f'del /f /q "{target}" >nul 2>&1\r\n'
            f'del /f /q "{bat_path}" >nul 2>&1\r\n'
        )
        bat_path.write_text(bat_content, encoding="utf-8")
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            ["cmd.exe", "/c", str(bat_path)],
            creationflags=creationflags,
            close_fds=True,
        )
    else:
        try:
            target.unlink(missing_ok=True)
        except Exception:
            pass
```

---

## 5. Verification Hook in the Agent Lifecycle

The agent runs `_verify_or_uninstall()` **on startup** and periodically (every `check_interval` seconds, default `60s`):

```python
def _verify_or_uninstall(server_url: str, admin_id: str, key: str, allow_self_delete: bool) -> bool:
    """Check internet + admin status. Returns False if agent should terminate/self-delete."""
    if not admin_id:
        return True
    if not has_internet(server_url):
        print("[print-agent] Offline / no internet — skipping admin status check.")
        return True

    verdict = check_admin_active(server_url, admin_id, key=key)
    if verdict.get("should_uninstall"):
        print(f"[print-agent] ADMIN INACTIVE: {verdict.get('reason')}")
        if allow_self_delete:
            print("[print-agent] Self-deleting print agent and local config...")
            self_delete_agent()
        else:
            print("[print-agent] --no-self-delete enabled; exiting without deleting file.")
        return False
    return True
```

---

## 6. Running the Agent

**Normal run (self-delete enabled):**
```powershell
python print_agent.py --server https://your-app.vercel.app --admin north_admin --name "Counter-1-PC"
```

**Dry-run / testing (exits if deactivated, does NOT delete the file):**
```powershell
python print_agent.py --server https://your-app.vercel.app --admin north_admin --no-self-delete
```
