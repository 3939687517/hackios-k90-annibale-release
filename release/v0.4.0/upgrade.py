#!/usr/bin/env python3
"""给已经刷入 hackiOS 的 REDMI K90 (annibale) 打上 App Store / 推送 / 短信验证码支持。

用法:
    python3 upgrade.py --root out/root.apfs --wifi-mac-file out/wifi-mac.txt -o out-v0.4.0 [--keep-work]

流程:
  1. 解开你自己的 root.apfs（里面是你的手机基带/蓝牙/相机固件与原有系统配置）
  2. 叠加 v0.3.11 基线文件（Irisin daemon、TrollStore、annibale-bootstrap/settingsd、
     libannibaleair/metal/tweaks 等）与 redwood 用户态栈（FairPlay 解密、本地 anisette、
     APNs 证书签发、注入库，含 fp96 的 st_dev 重绑定）及 launchd / 注入 / 内存限制 /
     在线校验配置；不覆盖你原有的设备固件
  3. 用 mkapfs.py 重新打包 root.apfs
  4. 用本包内的补丁内核 + flashboot + loader-shell + 你的 wifi-mac
     重新封装 boot-ios.img
  5. 若传入 --flash，则调用 flash.py 自动识别 iOS 所在槽位并刷入 boot-ios.img
"""
import argparse
import hashlib
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE / "tools"
sys.path.insert(0, str(TOOLS / "apfs"))
sys.path.insert(0, str(TOOLS / "hackios-xnu-kernel" / "xnuloader"))

STORE_TARGETS = (
    "Weather WeatherWidget weatherd AppStore appstored amsaccountsd amsengagementd storekitd "
    "itunesstored jetpackassetd accountsd appleaccountd akd mobileactivationd Maps Preferences passd "
    "itunescloudd amsondevicestoraged adprivacyd promotedcontentd absd installd installcoordinationd "
    "cdpd cloudd bird cloudphotod dataaccessd calaccessd com.apple.sbd ProtectedCloudKeySyncing apsd "
    "ckdiscretionaryd ind familycircled syncdefaultsd gamed"
)
FP_TARGETS = (
    "fileproviderd LocalStorageFileProvider runningboardd SharingUIService SharingViewService "
    "QuickLookUIExtension Preview VoiceMemos com.apple.MobileInstallationHelperService "
    "installd installcoordinationd com.apple.DocumentManager.Service"
)
INJECT_OURS = (
    "/annibale/lib/libredwood26_store.dylib",
    "/annibale/lib/libredwood26_ne.dylib",
    "/annibale/lib/libredwood26_fp.dylib",
    "/annibale/lib/libredwood26_oa.dylib",
)
JETSAM_OVERRIDES = {
    "com.redwood.nacd": {
        "ActiveSoftMemoryLimit": 192, "InactiveHardMemoryLimit": 128,
        "JetsamMemoryLimit": 192, "JetsamPriority": 100, "ThreadLimit": 32,
        "EnablePressuredExit": False,
    },
    "com.redwood.anisetted": {
        "ActiveSoftMemoryLimit": 48, "InactiveHardMemoryLimit": 32,
        "JetsamPriority": 100, "EnablePressuredExit": False,
    },
    "com.apple.apsd": {"ActiveSoftMemoryLimit": 48, "InactiveHardMemoryLimit": 32},
    "com.apple.cloudd": {"ActiveSoftMemoryLimit": 64, "InactiveHardMemoryLimit": 48},
    "com.apple.bird": {"ActiveSoftMemoryLimit": 48, "InactiveHardMemoryLimit": 32},
    "com.apple.cloudphotod": {"ActiveSoftMemoryLimit": 64, "InactiveHardMemoryLimit": 48},
    "com.apple.SecureBackupDaemon": {"ActiveSoftMemoryLimit": 48, "InactiveHardMemoryLimit": 32},
    "com.apple.protectedcloudstorage.protectedcloudkeysyncing": {
        "ActiveSoftMemoryLimit": 48, "InactiveHardMemoryLimit": 32,
    },
    "com.apple.ckdiscretionaryd": {"ActiveSoftMemoryLimit": 48, "InactiveHardMemoryLimit": 32},
    "com.apple.syncdefaultsd": {"ActiveSoftMemoryLimit": 48, "InactiveHardMemoryLimit": 32},
    "com.apple.gamed": {"ActiveSoftMemoryLimit": 64, "InactiveHardMemoryLimit": 48},
    # cameracaptured 启动后首次枚举流属性会瞬时占 ~600MB 内存（5 秒后归还流并转入 inactive）。
    # 必须显式覆盖 InactiveHardMemoryLimit，否则会继承 Daemon.Override.Global 的 6MB 硬限额被 FATAL EXC_RESOURCE 杀掉。
    "com.apple.cameracaptured": {
        "ActiveSoftMemoryLimit": 4310, "InactiveSoftMemoryLimit": 4310, "InactiveHardMemoryLimit": 4310,
    },
}


def say(msg):
    print(f"upgrade: {msg}", flush=True)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def extract_root(image, outdir):
    """把 root.apfs 解到目录（保留权限、属主、符号链接与文件内容），返回权限清单。

    清单条目为 (相对路径, mode, uid, gid, 链接目标bytes|None)。Windows 没有 POSIX 权限位、
    普通权限也建不了符号链接，所以后面靠 mkapfs 的 manifest 在镜像里还原这些属性，
    保证 Windows / macOS / Linux 打出来的 root.apfs 一致。
    """
    import apfs
    outdir.mkdir(parents=True, exist_ok=True)
    c = apfs.Container(str(image))
    vol = apfs.pick_volume(c, None)
    entries = []

    def walk(oid, dest, prefix):
        for name, fid, _dt in sorted(vol.dir_entries(oid)):
            ino = vol.inode(fid)
            p = dest / name
            rel = f"{prefix}/{name}" if prefix else name
            if ino is None:
                continue
            if ino.is_dir:
                p.mkdir(exist_ok=True)
                entries.append((rel, ino.mode, ino.owner, ino.group, None))
                try:
                    os.chmod(p, ino.mode & 0o7777)
                except OSError:
                    pass
                walk(fid, p, rel)
            elif ino.is_link:
                target = ino.symlink_target_bytes()
                entries.append((rel, ino.mode, ino.owner, ino.group, target))
                # Windows 需要开发者模式/管理员才能建符号链接，且文件型/目录型容易搞错：
                # 直接跳过，由 manifest 在镜像里重建（见 write_manifest / mkapfs.apply_manifest）
                if os.name != "nt":
                    try:
                        if p.exists() or p.is_symlink():
                            p.unlink()
                        os.symlink(target.decode("utf-8", "surrogateescape"), p)
                    except (OSError, NotImplementedError):
                        pass
            elif ino.is_reg:
                p.write_bytes(ino.contents())
                entries.append((rel, ino.mode, ino.owner, ino.group, None))
                try:
                    os.chmod(p, ino.mode & 0o7777)
                except OSError:
                    pass

    walk(2, outdir, "")
    return entries


def write_manifest(path, modes):
    """写 mkapfs 的 manifest（每行: mode uid gid 路径 [符号链接目标]，路径相对卷根、以 / 分隔）。"""
    lines = []
    for rel in sorted(modes):
        mode, uid, gid, target = modes[rel]
        line = b"%o\t%d\t%d\t%s" % (mode, uid, gid, rel.encode("utf-8", "surrogateescape"))
        if target is not None:
            if any(b in target for b in (b"\t", b"\n", b"\r")):
                raise SystemExit(f"符号链接目标含控制字符，无法写入 manifest: {rel}")
            line += b"\t" + target
        lines.append(line + b"\n")
    path.write_bytes(b"".join(lines))


def load_overlay_modes():
    """读取包内 overlay.modes（每行: 八进制 mode + 相对路径）；没有则用默认规则。"""
    mf = HERE / "overlay.modes"
    modes = {}
    if mf.is_file():
        for line in mf.read_text().splitlines():
            line = line.strip()
            if not line:
                continue
            mode_s, rel = line.split(None, 1)
            modes[rel] = int(mode_s, 8)
    return modes


def apply_overlay(tree, entries):
    """叠加 v0.3.11 基线文件与 redwood 用户态栈/配置，返回更新后的权限清单（{相对路径: [mode, uid, gid, target]}）。"""
    modes = {rel: [mode, uid, gid, target] for rel, mode, uid, gid, target in entries}

    def note(path, mode):
        modes[path.relative_to(tree).as_posix()] = [mode, 0, 0, None]

    def chmod_or_skip(path, mode):
        try:
            os.chmod(path, mode)
        except OSError:
            pass

    def mkdirs(path):
        missing = []
        p = path
        while not p.exists() and p != tree and tree in p.parents:
            missing.append(p)
            p = p.parent
        for d in reversed(missing):
            d.mkdir(exist_ok=True)
            note(d, 0o40755)

    overlay = HERE / "overlay"
    overlay_modes = load_overlay_modes()
    copied = 0
    for src in sorted(p for p in overlay.rglob("*") if p.is_file()):
        rel = src.relative_to(overlay).as_posix()
        dst = tree / rel
        mkdirs(dst.parent)
        shutil.copyfile(src, dst)
        mode = overlay_modes.get(rel)
        if mode is None:
            mode = 0o100755 if rel.startswith(("bin/", "lib/", "sbin/")) else 0o100644
        chmod_or_skip(dst, mode & 0o7777)
        note(dst, mode)
        copied += 1
    say(f"已叠加 v0.3.11 基线文件与 redwood 用户态栈：{copied} 个文件")

    # etc/inject.conf：去掉旧 redwood 行后追加 4 行
    ic = tree / "etc" / "inject.conf"
    lines = []
    if ic.is_file():
        lines = [l for l in ic.read_text().splitlines() if l.strip() and l.split()[0] not in INJECT_OURS]
    lines.append(f"/annibale/lib/libredwood26_store.dylib {STORE_TARGETS}")
    lines.append("/annibale/lib/libredwood26_ne.dylib nehelper")
    lines.append(f"/annibale/lib/libredwood26_fp.dylib {FP_TARGETS}")
    lines.append("/annibale/lib/libredwood26_oa.dylib online-auth-agent")
    mkdirs(ic.parent)
    ic.write_text("\n".join(lines) + "\n")
    chmod_or_skip(ic, 0o644)
    modes.setdefault(ic.relative_to(tree).as_posix(), [0o100644, 0, 0, None])

    # etc/rc.jobs：确保 redwood-enable 被拉起
    rc = tree / "etc" / "rc.jobs"
    txt = rc.read_text() if rc.is_file() else ""
    if "/annibale/bin/redwood-enable" not in txt:
        if txt and not txt.endswith("\n"):
            txt += "\n"
        txt += "/annibale/bin/redwood-enable &\n"
        rc.write_text(txt)
    chmod_or_skip(rc, 0o644)
    modes.setdefault(rc.relative_to(tree).as_posix(), [0o100644, 0, 0, None])

    # jetsamproperties：追加/更新 redwood 与云服务的内存上限
    for jp in sorted((tree / "LaunchDaemons").glob("com.apple.jetsamproperties*.plist")):
        jd = plistlib.loads(jp.read_bytes())
        ov = jd.setdefault("Version4", {}).setdefault("Daemon", {}).setdefault("Override", {})
        for label, vals in JETSAM_OVERRIDES.items():
            ov.setdefault(label, {}).update(vals)
        jp.write_bytes(plistlib.dumps(jd, fmt=plistlib.FMT_BINARY))
        chmod_or_skip(jp, 0o644)
        modes.setdefault(jp.relative_to(tree).as_posix(), [0o100644, 0, 0, None])

    # 既有的 LaunchDaemons 与 xpc/launchd.plist 缓存同步加入 redwood daemon（以及 v0.3.11 新增的 irisind daemon）
    anisetted = plistlib.loads((overlay / "LaunchDaemons" / "com.redwood.anisetted.plist").read_bytes())
    nacd = plistlib.loads((overlay / "LaunchDaemons" / "com.redwood.nacd.plist").read_bytes())
    irisind_p = overlay / "LaunchDaemons" / "wiki.qaq.irisind.plist"
    irisind = plistlib.loads(irisind_p.read_bytes()) if irisind_p.is_file() else None

    oa_file = tree / "LaunchDaemons" / "com.apple.online-authd.xpc.plist"
    if oa_file.is_file():
        oa = plistlib.loads(oa_file.read_bytes())
        ev = oa.get("LaunchEvents", {}).get("com.apple.xpc.activity", {})
        boot = ev.get("com.apple.mis.opportunistic-validation.boot")
        if isinstance(boot, dict) and boot.get("Delay", 0) > 1:
            boot["Delay"] = 1
            oa_file.write_bytes(plistlib.dumps(oa, fmt=plistlib.FMT_BINARY))
            chmod_or_skip(oa_file, 0o644)

    cache_p = tree / "xpc" / "launchd.plist"
    if cache_p.is_file():
        cache = plistlib.loads(cache_p.read_bytes())
        ld = cache.setdefault("LaunchDaemons", {})
        ld["/System/Library/LaunchDaemons/com.redwood.anisetted.plist"] = anisetted
        ld["/System/Library/LaunchDaemons/com.redwood.nacd.plist"] = nacd
        if irisind is not None:
            ld["/System/Library/LaunchDaemons/wiki.qaq.irisind.plist"] = irisind
        oa_job = ld.get("/System/Library/LaunchDaemons/com.apple.online-authd.xpc.plist")
        if isinstance(oa_job, dict):
            ev = oa_job.get("LaunchEvents", {}).get("com.apple.xpc.activity", {})
            boot = ev.get("com.apple.mis.opportunistic-validation.boot")
            if isinstance(boot, dict) and boot.get("Delay", 0) > 1:
                boot["Delay"] = 1
        cache_p.write_bytes(plistlib.dumps(cache, fmt=plistlib.FMT_BINARY))
        chmod_or_skip(cache_p, 0o644)
    else:
        say("警告: root 里没有 xpc/launchd.plist，redwood 守护进程可能不会自动启动")
    return modes


def run(cmd, **kw):
    say("运行: " + " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass
    ap = argparse.ArgumentParser(
        description="给已刷入 hackiOS 的 K90 叠加 App Store / 推送 / 短信验证码支持并生成新 boot-ios.img"
    )
    ap.add_argument("--root", type=Path, required=True, help="你原先刷入时生成的 root.apfs")
    ap.add_argument("--wifi-mac-file", type=Path, required=True,
                    help="你原先刷入时生成的 wifi-mac.txt（必须是本机 Android 的 wlan0 出厂地址）")
    ap.add_argument("-o", "--output", type=Path, default=Path("out-v0.4.0"), help="输出目录")
    ap.add_argument("--work", type=Path, help="中间目录（默认用临时目录，结束自动删除）")
    ap.add_argument("--keep-work", action="store_true", help="保留中间目录（解开的 root 树）")
    ap.add_argument("--flash", action="store_true", help="打包完成后自动刷入 boot-ios.img（自动识别 iOS 槽位）")
    ap.add_argument("--slot", choices=["auto", "a", "b"], default="auto", help="--flash 的目标槽位（默认 auto 自动识别）")
    ap.add_argument("--serial", help="--flash 使用的 fastboot 设备串口（多台设备时指定）")
    ap.add_argument("--fastboot", help="fastboot 可执行文件路径（默认从 PATH 查找）")
    ap.add_argument("-y", "--yes", action="store_true", help="--flash 在 LK fastboot 下按 current-slot 刷入时跳过确认")
    ap.add_argument("--no-reboot", action="store_true", help="--flash 刷入后不自动重启")
    args = ap.parse_args()

    if not args.root.is_file():
        raise SystemExit(f"{args.root}: 找不到 root.apfs")
    if not args.wifi_mac_file.is_file():
        raise SystemExit(f"{args.wifi_mac_file}: 找不到 wifi-mac 文件")
    from wifi_mac import read_factory_mac
    try:
        mac = read_factory_mac(args.wifi_mac_file)
    except ValueError:
        raise SystemExit("wifi-mac 文件不是一个合法的出厂 Wi-Fi 地址") from None

    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    if (out / "root.apfs").resolve() == args.root.resolve():
        raise SystemExit("输出目录不能覆盖输入的 root.apfs，请换一个 -o 目录")

    if args.work:
        work = args.work
        work.mkdir(parents=True, exist_ok=True)
        tmp = None
    else:
        tmp = tempfile.TemporaryDirectory(prefix="k90-upgrade-")
        work = Path(tmp.name)

    try:
        tree = work / "root"
        if tree.exists():
            shutil.rmtree(tree)
        say(f"解开 {args.root} ...")
        entries = extract_root(args.root, tree)
        say("叠加 redwood 用户态栈与配置 ...")
        modes = apply_overlay(tree, entries)
        manifest = work / "root.manifest"
        write_manifest(manifest, modes)

        spec = f"annibale={tree},manifest={manifest}"
        if any(ch in str(work) for ch in ",="):
            raise SystemExit("工作目录路径不能含 ',' 或 '='（mkapfs 的卷参数语法），请用 --work 指定一个简单路径")
        root_image = out / "root.apfs"
        say("重新打包 root.apfs ...")
        run([sys.executable, TOOLS / "apfs" / "mkapfs.py", "-z", "--plain", "fw", "-o", root_image,
             spec], stdout=subprocess.DEVNULL)

        say("封装 boot-ios.img（补丁内核 + 新 root.apfs + 你的 wifi-mac）...")
        payload = work / "payload.bin"
        run([sys.executable, TOOLS / "hackios-xnu-kernel" / "xnuloader" / "mkstandalone.py",
             "--kernel", HERE / "payload" / "kernel.bin",
             "--ramdisk", root_image,
             "--boot-image", HERE / "payload" / "flashboot.apfs",
             "-o", payload, "--no-lz4",
             "--wifi-mac-file", args.wifi_mac_file], stdout=subprocess.DEVNULL)
        boot = out / "boot-ios.img"
        run([sys.executable, TOOLS / "hackios-xnu-kernel" / "tools" / "reseal-loader-img.py",
             HERE / "payload" / "loader-shell.img", payload, "-o", boot], stdout=subprocess.DEVNULL)
        try:
            os.chmod(boot, 0o600)
        except OSError:
            pass

        print()
        print(f"完成。")
        print(f"  root.apfs   : {root_image}  ({root_image.stat().st_size} bytes, SHA-256 {sha256_file(root_image)})")
        print(f"  boot-ios.img: {boot}  ({boot.stat().st_size} bytes, SHA-256 {sha256_file(boot)})")
        print(f"  wifi mac    : {mac}")
        print()
        if args.flash:
            say("开始刷入（自动识别 iOS 所在槽位）...")
            flash_cmd = [sys.executable, HERE / "flash.py", boot.resolve(), "--slot", args.slot]
            if args.serial:
                flash_cmd += ["--serial", args.serial]
            if args.fastboot:
                flash_cmd += ["--fastboot", args.fastboot]
            if args.yes:
                flash_cmd += ["-y"]
            if args.no_reboot:
                flash_cmd += ["--no-reboot"]
            run(flash_cmd)
        else:
            print("刷机（推荐用包内 flash.py 自动识别 iOS 槽位，避免误刷 Android 分区）：")
            print(f"  python3 {HERE / 'flash.py'} {boot}")
            print("  或打包时直接加 --flash 一步生成并刷入。")
            print("手动刷机（先确认 iOS 所在槽位为 a 或 b，替换 <槽位>）：")
            print("  fastboot -s <串口> flash boot_<槽位> boot-ios.img")
            print("  fastboot -s <串口> set_active <槽位>")
            print("  fastboot -s <串口> reboot")
    finally:
        if tmp is not None and not args.keep_work:
            tmp.cleanup()


if __name__ == "__main__":
    main()
