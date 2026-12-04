import argparse

import discover


def devices():
    found = discover.load_hosts_devices()
    if not found:
        print("暂无设备")
        return
    for device in sorted(found.values(), key=lambda item: item["hostname"]):
        print(f"{device['ip']:<16} {device['hostname']}")


def main():
    parser = argparse.ArgumentParser(prog="mote")
    parser.add_argument("command", nargs="?", choices=("run", "devices"))
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
    elif args.command == "run":
        discover.run()
    else:
        devices()


if __name__ == "__main__":
    main()
