import argparse
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import discover

IS_WINDOWS = sys.platform == "win32"
LABEL = "com.hongzhe.mote"
PYTHON = Path("/usr/bin/python3")
INSTALL_DIR = Path("/usr/local/libexec/mote")
PLIST_FILE = Path("/Library/LaunchDaemons/com.hongzhe.mote.plist")
LOG_FILE = Path("/var/log/mote.log")
SERVICE = f"system/{LABEL}"


def require_admin():
    if not discover.is_admin():
        raise SystemExit("请以管理员身份运行")


def launchctl(*args):
    return subprocess.run(
        ["launchctl", *args],
        capture_output=True,
        text=True,
    )


def bootout():
    launchctl("bootout", SERVICE)


def is_loaded():
    return launchctl("print", SERVICE).returncode == 0


def install_launchd():
    config = {
        "Label": LABEL,
        "ProgramArguments": [
            str(PYTHON),
            "-u",
            str(INSTALL_DIR / "daemon.py"),
            "run",
        ],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "WorkingDirectory": str(INSTALL_DIR),
        "StandardOutPath": str(LOG_FILE),
        "StandardErrorPath": str(LOG_FILE),
        "ProcessType": "Background",
    }
    PLIST_FILE.write_bytes(plistlib.dumps(config))
    PLIST_FILE.chmod(0o644)
    launchctl("enable", SERVICE)
    result = launchctl("bootstrap", "system", str(PLIST_FILE))
    if result.returncode:
        raise SystemExit(result.stderr.strip() or "服务启动失败")


def install():
    require_admin()
    if not PYTHON.exists():
        raise SystemExit(f"缺少 Python：{PYTHON}")

    bootout()
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("daemon.py", "discover.py"):
        target = INSTALL_DIR / name
        shutil.copyfile(Path(__file__).resolve().parent / name, target)
        target.chmod(0o755)

    LOG_FILE.touch()
    LOG_FILE.chmod(0o644)
    install_launchd()
    print("Mote 已安装并启动")


def start():
    require_admin()
    if not PLIST_FILE.exists():
        raise SystemExit("Mote 尚未安装")
    if is_loaded():
        print("Mote 已运行")
        return
    launchctl("enable", SERVICE)
    result = launchctl("bootstrap", "system", str(PLIST_FILE))
    if result.returncode:
        raise SystemExit(result.stderr.strip() or "服务启动失败")
    print("Mote 已启动")


def stop():
    require_admin()
    bootout()
    print("Mote 已停止")


def status():
    result = launchctl("print", SERVICE)
    if result.returncode:
        print("Mote 未运行")
        return 1
    for line in result.stdout.splitlines():
        if line.strip().startswith(("state =", "pid =")):
            print(line.strip())
    return 0


def devices():
    found = discover.load_hosts_devices()
    if not found:
        print("暂无设备")
        return
    for device in sorted(found.values(), key=lambda item: item["hostname"]):
        print(f"{device['ip']:<16} {device['hostname']}")


def uninstall():
    require_admin()
    bootout()
    discover.sync_hosts({})
    for path in (
        discover.IDENTITY_FILE,
        discover.LEGACY_IDENTITY_FILE,
        discover.LEGACY_FINGERPRINT_FILE,
    ):
        path.unlink(missing_ok=True)
    PLIST_FILE.unlink(missing_ok=True)
    LOG_FILE.unlink(missing_ok=True)
    if INSTALL_DIR.exists():
        shutil.rmtree(INSTALL_DIR)
    print("Mote 已卸载")


def main():
    parser = argparse.ArgumentParser(prog="mote")
    commands = ("run", "devices") if IS_WINDOWS else (
        "run",
        "install",
        "start",
        "stop",
        "status",
        "devices",
        "uninstall",
    )
    parser.add_argument("command", nargs="?", choices=commands)
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return
    if args.command == "run":
        return discover.run()
    return globals()[args.command]()


if __name__ == "__main__":
    raise SystemExit(main())
