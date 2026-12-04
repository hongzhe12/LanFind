# Mote

Mote 是一个轻量级局域网设备发现工具。它通过 UDP 组播发现同一网络中的设备，并把设备映射写入系统 `hosts` 文件，让你可以使用稳定的主机名访问其他设备。

## 功能

- 自动发现同一局域网内的 Mote 设备
- 为设备生成稳定的 `lan-<名称>-<指纹>` 主机名
- 自动维护系统 `hosts` 文件中的 Mote 托管区块
- 设备失联 5 分钟后自动清理
- 支持 macOS 和 Windows

## 要求

- Python 3
- 管理员或 root 权限

## 使用

在项目目录安装：

```bash
pip install .
```

启动设备发现：

```bash
sudo mote run
```

Windows 请使用管理员终端：

```powershell
mote run
```

查看当前已写入的设备：

```bash
mote devices
```

也可以不安装，直接从源码运行：

```bash
sudo python3 discover.py --name "my-device"
```

`--name` 仅用于首次运行时设置设备别名。程序会保存设备身份，后续启动继续使用已保存的别名和指纹。

## hosts 文件

Mote 只修改以下标记之间的内容：

```text
# BEGIN MOTE MANAGED
# END MOTE MANAGED
```

修改后会自动刷新 DNS 缓存。程序不会改动托管区块之外的内容。

默认文件位置：

- macOS：`/etc/hosts`
- Windows：`C:\Windows\System32\drivers\etc\hosts`

设备身份文件位置：

- macOS：`/var/db/mote-identity.json`
- Windows：`C:\ProgramData\Mote\identity.json`

## 构建单文件可执行程序

安装 Nuitka 后运行：

```bash
pip install nuitka
./build.sh
```

输出文件位于 `dist/mote`。
