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
import tempfile
import time
import uuid
from pathlib import Path

GROUP = "224.0.0.167"
PORT = 53317
FINGERPRINT_FILE = Path("/var/db/lanfind-fingerprint")
HOSTS_FILE = Path("/etc/hosts")
BLOCK_BEGIN = "# BEGIN LAN-DISCOVERY MANAGED"
BLOCK_END = "# END LAN-DISCOVERY MANAGED"
EXPIRE_SECONDS = 5 * 60


def load_fingerprint():
    if FINGERPRINT_FILE.exists():
        return FINGERPRINT_FILE.read_text().strip()
    fingerprint = str(uuid.uuid4())
    FINGERPRINT_FILE.write_text(fingerprint)
    FINGERPRINT_FILE.chmod(0o644)
    return fingerprint


def hostname_for(alias, fingerprint, devices):
    alias = re.sub(r"[^a-z0-9-]+", "-", str(alias or "").lower())
    alias = re.sub(r"-+", "-", alias).strip("-")[:30].strip("-") or "device"
    clean = re.sub(r"[^a-z0-9]", "", fingerprint.lower())
    suffix = clean[:6] + hashlib.sha256(fingerprint.encode()).hexdigest()
    used = {
        device["hostname"]
        for device_id, device in devices.items()
        if device_id != fingerprint
    }
    max_length = min(len(suffix), 63 - len(alias) - len("lan-") - 1)
    for length in range(6, max_length + 1):
        hostname = f"lan-{alias}-{suffix[:length]}"
        if hostname not in used:
            return hostname
    raise ValueError(f"无法生成唯一主机名：{alias}")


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


def flush_dns_cache():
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


def sync_hosts(devices):
    content = HOSTS_FILE.read_text()
    begin_count = len(re.findall(rf"^{re.escape(BLOCK_BEGIN)}\s*$", content, re.M))
    end_count = len(re.findall(rf"^{re.escape(BLOCK_END)}\s*$", content, re.M))
    if begin_count != end_count:
        raise RuntimeError("托管区块标记不完整，拒绝修改 /etc/hosts")

    block_pattern = re.compile(
        rf"^{re.escape(BLOCK_BEGIN)}\s*$.*?^{re.escape(BLOCK_END)}\s*\n?",
        re.M | re.S,
    )
    clean = block_pattern.sub("", content)
    updated = clean.rstrip("\n") + "\n"
    if devices:
        updated += "\n" + render_hosts(devices)
    elif clean == content:
        return
    if updated == content:
        return

    original = os.stat(HOSTS_FILE)
    fd, temp_name = tempfile.mkstemp(
        prefix=".lanfind-hosts.", dir=str(HOSTS_FILE.parent)
    )
    try:
        with os.fdopen(fd, "w") as temp_file:
            temp_file.write(updated)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.chown(temp_name, original.st_uid, original.st_gid)
        os.chmod(temp_name, stat.S_IMODE(original.st_mode))
        os.replace(temp_name, HOSTS_FILE)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    flush_dns_cache()


def stop(signum, frame):
    raise KeyboardInterrupt


def main():
    if os.geteuid() != 0:
        raise SystemExit("请使用 sudo 运行")

    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default=platform.node())
    name = parser.parse_args().name
    fingerprint = load_fingerprint()

    info = {
        "alias": name,
        "version": "2.2",
        "deviceModel": platform.system(),
        "deviceType": "desktop",
        "fingerprint": fingerprint,
        "port": PORT,
        "protocol": "http",
        "download": False,
    }

    devices = {}
    signal.signal(signal.SIGTERM, stop)
    sync_hosts(devices)

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", PORT))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("223.5.5.5", 80))
                local_ip = s.getsockname()[0]
            sock.setsockopt(
                socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip)
            )
            sock.setsockopt(
                socket.IPPROTO_IP,
                socket.IP_ADD_MEMBERSHIP,
                socket.inet_aton(GROUP) + socket.inet_aton(local_ip),
            )
            sock.settimeout(1)

            print(f"设备已启动：{name}")

            while True:
                changed = False
                try:
                    data, addr = sock.recvfrom(65535)
                    peer = json.loads(data.decode())
                    peer_fingerprint = peer.get("fingerprint")

                    if peer_fingerprint == fingerprint:
                        pass
                    elif isinstance(peer_fingerprint, str) and peer_fingerprint:
                        if peer.get("announce") is True:
                            sock.sendto(
                                json.dumps({**info, "announce": False}).encode(),
                                (GROUP, PORT),
                            )

                        old = devices.get(peer_fingerprint)
                        hostname = hostname_for(
                            peer.get("alias"), peer_fingerprint, devices
                        )
                        devices[peer_fingerprint] = {
                            "ip": addr[0],
                            "hostname": hostname,
                            "last_seen": time.monotonic(),
                        }
                        if (
                            old is None
                            or old["ip"] != addr[0]
                            or old["hostname"] != hostname
                        ):
                            changed = True
                            print(f"{peer['alias']:<20} {addr[0]} -> {hostname}")

                except socket.timeout:
                    sock.sendto(
                        json.dumps({**info, "announce": True}).encode(), (GROUP, PORT)
                    )
                except (json.JSONDecodeError, UnicodeDecodeError):
                    pass

                expired = [
                    device_id
                    for device_id, device in devices.items()
                    if time.monotonic() - device["last_seen"] >= EXPIRE_SECONDS
                ]
                for device_id in expired:
                    print(f"已过期：{devices[device_id]['hostname']}")
                    del devices[device_id]
                    changed = True
                if changed:
                    sync_hosts(devices)

    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
