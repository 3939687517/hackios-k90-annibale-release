#!/usr/bin/env python3
"""把 hackiOS 的 boot-ios.img 刷入 iOS（xnuloader）所在的 boot 槽位，自动识别 A/B。

用法:
    python3 flash.py out-v0.4.0/boot-ios.img
    python3 flash.py out-v0.4.0/boot-ios.img --slot b --serial 8f343ef4 -y
    python3 flash.py out-v0.4.0/boot-ios.img --dry-run   # 只检测并打印计划，不刷机

槽位识别规则:
  - 手机处于 xnuloader fastboot（getvar product = xnuloader，串口常显示为 xnuloader）：
    读取 xnuloader 启动日志中按镜像头识别出的 loader_slot（boot_a / boot_b 哪个装着 loader），
    最准确。
      * 纯 loader 驻留（无运行中的内核）：直接由 xnuloader 刷入，它会再次拒绝非 loader 槽位。
      * iOS 内核正在运行（Native USB 驻留 fastboot）：此时 loader 禁止写存储（flash: 会被
        lc_blocked_cmd 拒绝），脚本会先 reboot-bootloader 切到 LK 原生 fastboot，沿用已读到的
        精确 loader_slot 刷入并 set_active，无需人工确认。
  - 手机直接在 LK 原生 fastboot（串口为 8f343ef4 等，product 非 xnuloader）：
    只能用 getvar current-slot（当前 GPT 活跃槽位）推断；若刚启动过 Android 该值可能是
    Android 的槽位，因此默认要求交互确认（非交互环境需显式加 -y 或 --slot a/b）。
"""
import argparse
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SLOT_LOADER_MARKER = b"hackios.loader=xnuloader"


def say(msg):
    print(f"flash: {msg}", flush=True)


def decode_out(b):
    return b.decode("utf-8", "replace") if isinstance(b, bytes) else str(b)


def find_fastboot(specified=None):
    cand = specified or os.environ.get("FASTBOOT")
    if cand:
        p = Path(cand)
        if p.is_file() or shutil.which(str(cand)):
            return str(cand)
        raise SystemExit(f"指定的 fastboot 不存在: {cand}")
    found = shutil.which("fastboot") or shutil.which("fastboot.exe")
    if found:
        return found
    for local in (HERE / "fastboot.exe", Path.cwd() / "fastboot.exe"):
        if local.is_file():
            return str(local)
    raise SystemExit("找不到 fastboot：请安装 platform-tools 并加入 PATH，或用 --fastboot 指定 fastboot 路径")


def fb_run(fastboot, serial, args, check=True, timeout=300):
    cmd = [fastboot] + (["-s", serial] if serial else []) + [str(a) for a in args]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"fastboot 命令超时: {' '.join(cmd)}")
    except OSError as e:
        raise SystemExit(f"无法执行 fastboot ({fastboot}): {e}")
    out = decode_out(r.stdout) + "\n" + decode_out(r.stderr)
    if check and (r.returncode != 0 or "FAILED (" in out or "\nFAILED" in out):
        raise SystemExit(f"fastboot 失败: {' '.join(cmd)}\n{out.strip()}")
    return out


def list_devices(fastboot):
    out = fb_run(fastboot, None, ["devices"], check=False, timeout=30)
    serials = []
    for line in out.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "fastboot" and parts[0] not in serials:
            serials.append(parts[0])
    return serials


def getvar(fastboot, serial, name):
    out = fb_run(fastboot, serial, ["getvar", name], check=False, timeout=60)
    m = re.search(r"(?m)^" + re.escape(name) + r":\s*([^\r\n]*)", out)
    if m:
        val = m.group(1).strip()
        return "" if val.startswith("(bootloader)") and not val[len("(bootloader)"):].strip() else val
    return ""


def resolve_device(fastboot, serial_arg):
    devices = list_devices(fastboot)
    if serial_arg:
        if devices and serial_arg not in devices:
            raise SystemExit(f"设备 {serial_arg} 不在 fastboot devices 列表中（当前: {', '.join(devices) or '无'}）")
        return serial_arg, devices
    if not devices:
        raise SystemExit("未检测到 fastboot 设备。请让手机进入 fastboot 后重试（可先用 fastboot devices 查看）。")
    if len(devices) > 1:
        raise SystemExit(f"检测到多台 fastboot 设备（{', '.join(devices)}），请用 --serial 指定")
    return devices[0], devices


def detect_xnuloader_loader_slot(fastboot, serial):
    """从 xnuloader 启动日志读取按 boot 分区镜像头识别出的 loader_slot。"""
    tmp_name = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="k90-xnulog-", suffix=".log")
        os.close(fd)
        fb_run(fastboot, serial, ["oem", "log"], check=False, timeout=60)
        fb_run(fastboot, serial, ["get_staged", tmp_name], check=False, timeout=120)
        data = Path(tmp_name).read_bytes()
    except (OSError, SystemExit):
        return None
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    matches = re.findall(rb"loader_slot=([ab])\s+android_slot=([ab])", data)
    if matches:
        loader, android = matches[-1]
        if loader != android:
            return loader.decode()
    kinds = re.findall(rb"boot_a=([012]) boot_b=([012])", data)
    if kinds:
        a, b = int(kinds[-1][0]), int(kinds[-1][1])
        if a == 1 and b == 2:
            return "a"
        if b == 1 and a == 2:
            return "b"
    return None


def boot_image_kind(head, capacity):
    """与 xnuloader slot_choice.h 一致的镜像类型判断：返回 'loader' / 'android' / 'unknown'。"""
    def u32(off):
        return struct.unpack_from("<I", head, off)[0]

    if len(head) < 48 or head[:8] != b"ANDROID!":
        return "unknown"
    version = u32(40)
    page = u32(36)
    kernel = u32(8)
    ramdisk = u32(16)
    os_ver = u32(44)
    signature = 0
    if version == 1:
        if page not in (2048, 4096):
            return "unknown"
    elif version in (3, 4):
        hdr_size = 1580 if version == 3 else 1584
        if len(head) < hdr_size or u32(20) != hdr_size or u32(24) or u32(28) or u32(32) or page:
            return "unknown"
        page = 4096
        ramdisk = u32(12)
        os_ver = u32(16)
        if version == 4:
            signature = u32(1580)
    else:
        return "unknown"
    rd = page + (kernel + page - 1) // page * page
    if (kernel < 3 or page + 3 > len(head) or page + kernel > capacity
            or (ramdisk and rd + ramdisk > capacity)
            or (signature and rd + (ramdisk + page - 1) // page * page + signature > capacity)):
        return "unknown"
    gzip = head[page] == 0x1F and head[page + 1] == 0x8B
    if version == 1:
        return "loader" if gzip else "unknown"
    marked = head[44:44 + len(SLOT_LOADER_MARKER) + 1] == SLOT_LOADER_MARKER + b"\0"
    if marked:
        return "loader" if (gzip and head[page + 2] == 8 and os_ver) else "unknown"
    if version == 4 and not gzip and kernel >= 60 and len(head) >= page + 60 and head[page + 56:page + 60] == b"ARMd":
        return "android"
    return "unknown"


def xnuloader_kernel_live(fastboot, serial):
    """检测 xnuloader 后面是否有正在运行的 iOS 内核（活内核下禁止 flash:）。"""
    out = fb_run(fastboot, serial, ["oem", "sh", "true"], check=False, timeout=30)
    return "OKAY" in out and "no kernel is running" not in out


def switch_xnuloader_to_lk(fastboot, old_serial, timeout=90):
    """从 xnuloader 执行 reboot-bootloader 进入 LK 原生 fastboot，返回新的设备串口。"""
    say("当前为 iOS 运行中的驻留 xnuloader fastboot（禁止直接写 boot 分区），执行 reboot-bootloader 切到 LK fastboot ...")
    fb_run(fastboot, old_serial, ["reboot-bootloader"], check=False, timeout=60)
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(1.0)
        devices = [d for d in list_devices(fastboot) if d != old_serial]
        if devices:
            say(f"已进入 LK fastboot，新串口: {devices[0]}")
            return devices[0]
    raise SystemExit("等待 LK fastboot 设备超时。请运行 fastboot devices 查看新串口，再用 --serial 指定重试。")


def validate_image(path):
    p = Path(path)
    if not p.is_file():
        raise SystemExit(f"找不到镜像文件: {p}")
    size = p.stat().st_size
    with open(p, "rb") as f:
        head = f.read(8192)
    if len(head) < 4096:
        raise SystemExit(f"镜像太小，不像 boot-ios.img: {p}")
    kind = boot_image_kind(head, size)
    if kind != "loader":
        raise SystemExit(
            f"{p} 不是 hackiOS loader 引导镜像（检测结果: {kind}）。\n"
            "为避免误刷 Android 分区，已中止；请确认选择 upgrade.py 生成的 boot-ios.img。"
        )
    return p.resolve(), size


def default_image():
    for cand in (HERE / "out-v0.4.0" / "boot-ios.img",
                 Path.cwd() / "out-v0.4.0" / "boot-ios.img",
                 Path.cwd() / "boot-ios.img"):
        if cand.is_file():
            return cand
    raise SystemExit("未指定镜像，也未在默认位置找到 boot-ios.img；请传入路径：python3 flash.py out-v0.4.0/boot-ios.img")


def build_parser():
    ap = argparse.ArgumentParser(description="自动识别 iOS 所在槽位并刷入 hackiOS 的 boot-ios.img")
    ap.add_argument("image", nargs="?", type=Path, help="boot-ios.img 路径（默认自动查找 out-v0.4.0/boot-ios.img）")
    ap.add_argument("--slot", choices=["auto", "a", "b"], default="auto",
                    help="目标槽位：auto 自动识别（默认），或强制 a / b")
    ap.add_argument("--serial", help="fastboot 设备串口（多台设备或指定 LK / xnuloader 时）")
    ap.add_argument("--fastboot", help="fastboot 可执行文件路径（默认从 PATH 查找）")
    ap.add_argument("-y", "--yes", action="store_true",
                    help="LK fastboot 下用 current-slot 推断槽位时跳过交互确认")
    ap.add_argument("--no-reboot", action="store_true", help="刷入完成后不自动重启手机")
    ap.add_argument("--dry-run", action="store_true", help="只检测并打印将执行的命令，不写入、不重启")
    return ap


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    image_path, size = validate_image(args.image if args.image is not None else default_image())
    fastboot = find_fastboot(args.fastboot)
    serial, _ = resolve_device(fastboot, args.serial)
    product = getvar(fastboot, serial, "product")
    is_xnuloader = (product == "xnuloader") or (serial == "xnuloader")
    mode = "xnuloader" if is_xnuloader else "lk"
    cur_slot = getvar(fastboot, serial, "current-slot")

    say(f"设备串口: {serial}  product={product or '(未知)'}  模式={mode} fastboot")
    say(f"镜像: {image_path} ({size} bytes，loader 镜像自检通过)")
    say(f"getvar current-slot = {cur_slot or '(读取失败)'}")

    slot_exact = False
    if args.slot in ("a", "b"):
        slot = args.slot
        slot_exact = True
        say(f"使用手动指定槽位: {slot}")
    elif mode == "xnuloader":
        slot = detect_xnuloader_loader_slot(fastboot, serial)
        if slot:
            slot_exact = True
            say(f"从 xnuloader 镜像头扫描结果识别 loader_slot = {slot}")
        else:
            slot = cur_slot if cur_slot in ("a", "b") else ""
            if slot:
                say(f"未能解析 loader_slot 日志，回退使用 current-slot = {slot}")
        if slot not in ("a", "b"):
            raise SystemExit("无法自动识别 loader 槽位，请用 --slot a 或 --slot b 明确指定")
    else:
        if cur_slot not in ("a", "b"):
            raise SystemExit("LK fastboot 下未能读取 current-slot，请用 --slot a 或 --slot b 指定 iOS 所在槽位")
        slot = cur_slot
        say(f"LK fastboot 下按 current-slot 推断目标槽位为 {slot}")

    live_kernel = xnuloader_kernel_live(fastboot, serial) if mode == "xnuloader" else False
    use_lk_write = (mode == "lk") or live_kernel
    need_confirm = use_lk_write and not slot_exact

    target_part = f"boot_{slot}"
    if args.dry_run:
        print("\n[dry-run] 计划执行（未执行任何写操作）：")
        if live_kernel:
            print(f"  {fastboot} -s {serial} reboot-bootloader   # 切到 LK fastboot 后自动获取新串口")
        lk_ser = "<LK串口>" if live_kernel else serial
        print(f"  {fastboot} -s {lk_ser} flash {target_part} {image_path}")
        if use_lk_write:
            print(f"  {fastboot} -s {lk_ser} set_active {slot}")
        if not args.no_reboot:
            print(f"  {fastboot} -s {lk_ser} reboot")
        return 0

    if need_confirm and not args.yes:
        print()
        print(f"⚠️ 即将把 {image_path.name} 刷入 {target_part} 并 set_active {slot}。")
        print("   注意：该槽位来自 LK 的 current-slot；如果你刚启动过 Android、当前活跃槽位属于 Android，")
        print("   把 hackiOS 刷进去会覆盖 Android 的 boot 分区。若能进入 xnuloader fastboot（串口 xnuloader）刷入则更准确。")
        if not sys.stdin.isatty():
            raise SystemExit("当前为非交互输入环境，未刷入。确认无误请加 -y，或显式指定 --slot a / --slot b。")
        ans = input(f"确认刷入 {target_part} 吗？输入 y 继续: ").strip().lower()
        if ans not in ("y", "yes"):
            raise SystemExit("已取消，未写入任何分区。")

    if live_kernel:
        serial = switch_xnuloader_to_lk(fastboot, serial)
        mode = "lk"

    if mode == "xnuloader":
        say(f"通过 xnuloader 刷入 {target_part} ...")
        out = fb_run(fastboot, serial, ["flash", target_part, str(image_path)], check=False, timeout=600)
        if "FAILED" in out or "fastboot: error" in out:
            if "a kernel is running" in out or "may still hold memory" in out:
                serial = switch_xnuloader_to_lk(fastboot, serial)
                mode = "lk"
            else:
                raise SystemExit(f"xnuloader 刷入失败:\n{out.strip()}")

    if mode == "lk":
        say(f"通过 LK fastboot 刷入 {target_part} ...")
        fb_run(fastboot, serial, ["flash", target_part, str(image_path)], timeout=600)
        say(f"set_active {slot} ...")
        fb_run(fastboot, serial, ["set_active", slot], timeout=60)
    else:
        # xnuloader 的 slot_flash_boot_image 在写入完成后会执行 slot_maintain_current() 同步 GPT，
        # 且不支持 LK 的 set_active 命令，这里不调用。
        say("xnuloader 已自动维护 loader 槽位的 GPT 激活状态")

    if args.no_reboot:
        say("完成（按 --no-reboot 未重启）。")
        return 0
    say("重启手机 ...")
    fb_run(fastboot, serial, ["reboot"], check=False, timeout=60)
    say("完成。手机将启动 iOS；如未自动重启，请长按电源键或手动执行 fastboot reboot。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
