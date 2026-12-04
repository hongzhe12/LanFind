import argparse
import hashlib
import json
import os
import platform
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

GROUP = "224.0.0.167"
PORT = 53317
IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    PROGRAM_DATA = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    IDENTITY_FILE = PROGRAM_DATA / "Mote" / "identity.json"
    LEGACY_IDENTITY_FILE = PROGRAM_DATA / "Mote" / "lanfind-identity.json"
    LEGACY_FINGERPRINT_FILE = (
        Path(os.environ.get("SystemDrive", "C:")) / "var" / "db" / "lanfind-fingerprint"
    )
    HOSTS_FILE = (
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "System32"
        / "drivers"
        / "etc"
        / "hosts"
    )
else:
    IDENTITY_FILE = Path("/var/db/mote-identity.json")
    LEGACY_IDENTITY_FILE = Path("/var/db/lanfind-identity.json")
    LEGACY_FINGERPRINT_FILE = Path("/var/db/lanfind-fingerprint")
    HOSTS_FILE = Path("/etc/hosts")
BLOCK_BEGIN = "# BEGIN MOTE MANAGED"
BLOCK_END = "# END MOTE MANAGED"
LEGACY_BLOCK_BEGIN = "# BEGIN LAN-DISCOVERY MANAGED"
LEGACY_BLOCK_END = "# END LAN-DISCOVERY MANAGED"
EXPIRE_SECONDS = 5 * 60
NETWORK_CHECK_SECONDS = 10
NETWORK_RETRY_SECONDS = 3
PERSISTED_PREFIX = "persisted:"


def load_identity(name):
    if IDENTITY_FILE.exists():
        identity = json.loads(IDENTITY_FILE.read_text(encoding="utf-8"))
        return identity["alias"], identity["fingerprint"]

    if LEGACY_IDENTITY_FILE.exists():
        identity = json.loads(LEGACY_IDENTITY_FILE.read_text(encoding="utf-8"))
    else:
        fingerprint = (
            LEGACY_FINGERPRINT_FILE.read_text(encoding="utf-8").strip()
            if LEGACY_FINGERPRINT_FILE.exists()
            else str(uuid.uuid4())
        )
        identity = {"alias": name or platform.node(), "fingerprint": fingerprint}
    IDENTITY_FILE.parent.mkdir(parents=True, exist_ok=True)
    IDENTITY_FILE.write_text(
        json.dumps(identity, ensure_ascii=False), encoding="utf-8"
    )
    IDENTITY_FILE.chmod(0o644)
    return identity["alias"], identity["fingerprint"]


def hostname_for(alias, fingerprint):
    alias = re.sub(r"[^a-z0-9-]+", "-", str(alias or "").lower())
    alias = re.sub(r"-+", "-", alias).strip("-")[:30].strip("-") or "device"
    clean = re.sub(r"[^a-z0-9]", "", fingerprint.lower())
    suffix = clean[:6] or hashlib.sha256(fingerprint.encode()).hexdigest()[:6]
    return f"lan-{alias}-{suffix}"


def render_hosts(devices):
    lines = [
        BLOCK_BEGIN,
        *(
            f"{device['ip']} {device['hostname']}"
            for device in sorted(devices.values(), key=lambda item: item["hostname"])
        ),
        BLOCK_END,
    ]
    return "\n".join(lines) + "\n"


def load_hosts_devices():
    content = HOSTS_FILE.read_text(encoding="utf-8")
    match = re.search(
        rf"^{re.escape(BLOCK_BEGIN)}\s*$(.*?)^{re.escape(BLOCK_END)}\s*$",
        content,
        re.M | re.S,
    )
    if match is None:
        match = re.search(
            rf"^{re.escape(LEGACY_BLOCK_BEGIN)}\s*$(.*?)^"
            rf"{re.escape(LEGACY_BLOCK_END)}\s*$",
            content,
            re.M | re.S,
        )
    if match is None:
        return {}

    now = time.monotonic()
    devices = {}
    for line in match.group(1).splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[0].startswith("#"):
            continue
        hostname = parts[1]
        devices[PERSISTED_PREFIX + hostname] = {
            "ip": parts[0],
            "hostname": hostname,
            "last_seen": now,
        }
    return devices


def update_device(devices, ip, alias, fingerprint):
    old = devices.get(fingerprint)
    hostname = old["hostname"] if old else hostname_for(alias, fingerprint)
    same_ip_live = any(
        device_id != fingerprint
        and not device_id.startswith(PERSISTED_PREFIX)
        and device["ip"] == ip
        for device_id, device in devices.items()
    )
    if same_ip_live:
        return None

    changed = False
    for device_id, device in list(devices.items()):
        if device_id.startswith(PERSISTED_PREFIX) and (
            device["ip"] == ip or device["hostname"] == hostname
        ):
            del devices[device_id]
            changed = True

    devices[fingerprint] = {
        "ip": ip,
        "hostname": hostname,
        "last_seen": time.monotonic(),
    }
    changed = changed or (
        old is None or old["ip"] != ip or old["hostname"] != hostname
    )
    return hostname, changed


def flush_dns_cache():
    if IS_WINDOWS:
        subprocess.run(
            ["ipconfig", "/flushdns"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return
    subprocess.run(
        ["dscacheutil", "-flushcache"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        ["killall", "-HUP", "mDNSResponder"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def is_admin():
    if IS_WINDOWS:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    return os.geteuid() == 0


def local_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("223.5.5.5", 80))
        return sock.getsockname()[0]


def open_socket():
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    except OSError as error:
        raise ConnectionError(str(error)) from error
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", PORT))
        current_ip = local_ip()
        if not current_ip or current_ip == "0.0.0.0":
            raise OSError("没有可用的网络连接")
        sock.setsockopt(
            socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(current_ip)
        )
        sock.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_ADD_MEMBERSHIP,
            socket.inet_aton(GROUP) + socket.inet_aton(current_ip),
        )
        sock.settimeout(1)
        return sock, current_ip
    except OSError as error:
        sock.close()
        raise ConnectionError(str(error)) from error


def expire_devices(devices):
    expired = [
        device_id
        for device_id, device in devices.items()
        if time.monotonic() - device["last_seen"] >= EXPIRE_SECONDS
    ]
    for device_id in expired:
        print(f"已过期：{devices[device_id]['hostname']}")
        del devices[device_id]
    return bool(expired)


def sync_hosts(devices):
    content = HOSTS_FILE.read_text(encoding="utf-8")
    begins = (BLOCK_BEGIN, LEGACY_BLOCK_BEGIN)
    ends = (BLOCK_END, LEGACY_BLOCK_END)
    begin_count = sum(
        len(re.findall(rf"^{re.escape(marker)}\s*$", content, re.M))
        for marker in begins
    )
    end_count = sum(
        len(re.findall(rf"^{re.escape(marker)}\s*$", content, re.M))
        for marker in ends
    )
    if begin_count != end_count:
        raise RuntimeError("托管区块标记不完整，拒绝修改 /etc/hosts")

    clean = content
    for begin, end in zip(begins, ends):
        block_pattern = re.compile(
            rf"^{re.escape(begin)}\s*$.*?^{re.escape(end)}\s*\n?",
            re.M | re.S,
        )
        clean = block_pattern.sub("", clean)
    updated = clean.rstrip("\n") + "\n"
    if devices:
        updated += "\n" + render_hosts(devices)
    elif clean == content:
        return
    if updated == content:
        return

    original = os.stat(HOSTS_FILE)
    fd, temp_name = tempfile.mkstemp(
        prefix=".mote-hosts.", dir=str(HOSTS_FILE.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as temp_file:
            temp_file.write(updated)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        if not IS_WINDOWS:
            os.chown(temp_name, original.st_uid, original.st_gid)
        os.chmod(temp_name, stat.S_IMODE(original.st_mode))
        os.replace(temp_name, HOSTS_FILE)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    flush_dns_cache()


def stop(signum, frame):
    raise KeyboardInterrupt


def run(name=None):
    if not is_admin():
        raise SystemExit("请以管理员身份运行")

    name = name or platform.node()
    alias, fingerprint = load_identity(name)

    info = {
        "alias": alias,
        "version": "2.2",
        "deviceModel": platform.system(),
        "deviceType": "desktop",
        "fingerprint": fingerprint,
        "port": PORT,
        "protocol": "http",
        "download": False,
    }

    devices = load_hosts_devices()
    signal.signal(signal.SIGTERM, stop)

    while True:
        try:
            sock, current_ip = open_socket()
            with sock:
                print(f"设备已启动：{alias}")
                next_network_check = time.monotonic() + NETWORK_CHECK_SECONDS

                while True:
                    changed = False
                    try:
                        data, addr = sock.recvfrom(65535)
                    except socket.timeout:
                        try:
                            sock.sendto(
                                json.dumps({**info, "announce": True}).encode(),
                                (GROUP, PORT),
                            )
                        except OSError as error:
                            raise ConnectionError(str(error)) from error
                        data = None
                    except OSError as error:
                        raise ConnectionError(str(error)) from error

                    if data is not None:
                        try:
                            peer = json.loads(data.decode())
                        except (json.JSONDecodeError, UnicodeDecodeError):
                            peer = None
                    else:
                        peer = None

                    if peer is not None:
                        peer_fingerprint = peer.get("fingerprint")

                        if peer_fingerprint == fingerprint:
                            pass
                        elif isinstance(peer_fingerprint, str) and peer_fingerprint:
                            if peer.get("announce") is True:
                                try:
                                    sock.sendto(
                                        json.dumps(
                                            {**info, "announce": False}
                                        ).encode(),
                                        (GROUP, PORT),
                                    )
                                except OSError as error:
                                    raise ConnectionError(str(error)) from error

                            result = update_device(
                                devices,
                                addr[0],
                                peer.get("alias"),
                                peer_fingerprint,
                            )
                            if result:
                                hostname, mapping_changed = result
                                if mapping_changed:
                                    changed = True
                                    print(
                                        f"{str(peer.get('alias') or 'device'):<20} "
                                        f"{addr[0]} -> {hostname}"
                                    )

                    if time.monotonic() >= next_network_check:
                        try:
                            latest_ip = local_ip()
                        except OSError as error:
                            raise ConnectionError(str(error)) from error
                        if latest_ip != current_ip:
                            raise ConnectionError("网络地址已变化")
                        next_network_check = (
                            time.monotonic() + NETWORK_CHECK_SECONDS
                        )

                    if expire_devices(devices):
                        changed = True
                    if changed:
                        sync_hosts(devices)

        except ConnectionError as error:
            print(f"网络不可用，{NETWORK_RETRY_SECONDS} 秒后重试：{error}", flush=True)
            if expire_devices(devices):
                sync_hosts(devices)
            try:
                time.sleep(NETWORK_RETRY_SECONDS)
            except KeyboardInterrupt:
                return
        except KeyboardInterrupt:
            return


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default=platform.node())
    run(parser.parse_args().name)


if __name__ == "__main__":
    main()
