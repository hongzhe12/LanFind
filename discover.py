import argparse
import json
import socket
import uuid
import platform
import time

GROUP = "224.0.0.167"
PORT = 53317


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default=platform.node())
    name = parser.parse_args().name

    info = {
        "alias": name,
        "version": "2.2",
        "deviceModel": platform.system(),
        "deviceType": "desktop",
        "fingerprint": str(uuid.uuid4()),
        "port": PORT,
        "protocol": "http",
        "download": False,
    }

    devices = {}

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
            try:
                data, addr = sock.recvfrom(65535)
                peer = json.loads(data.decode())

                if peer.get("fingerprint") == info["fingerprint"]:
                    continue

                if peer.get("announce") is True:
                    sock.sendto(
                        json.dumps({**info, "announce": False}).encode(), (GROUP, PORT)
                    )

                key = peer.get("fingerprint")
                if key and peer.get("alias") and key not in devices:
                    devices[key] = addr[0]
                    print(f"{peer['alias']:<20} {addr[0]}")

            except socket.timeout:
                sock.sendto(
                    json.dumps({**info, "announce": True}).encode(), (GROUP, PORT)
                )
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass


if __name__ == "__main__":
    main()
