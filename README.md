# HackiOS Redmi K90 (annibale) — Public Releases

本仓库用于公开发布 Redmi K90（代号 `annibale`）的 HackiOS 固件包与打包/刷机脚本。

## 功能概览（基于上游 v0.3.11 二次修改）

本固件包在保留原数据分区的前提下，为已成功刷入 hackiOS 的 K90 叠加以下能力：

### 1. App Store 正常获取与安装应用（含新应用）
- 内核 `/dev/hakios_fp` 按页透明 FairPlay 解密，配合本机 `redwood_anisetted`（本地 anisette 服务）与 App Store / installd 注入，实现 App Store 登录后**正常获取、下载并安装应用（包括此前未获取过的应用）**。
- 已修复升级后旧应用闪退（fp96 实时重绑 `st_dev`）与商店页图标直角占位（fp100 真实 artwork + 圆角遮罩）问题。

### 2. 消息推送（APNs）与 iCloud
- 本机 `redwood_nacd` 直接签发 APNs 客户端证书，`apsd` 独立直连 Apple 生产推送服务（`courier.push.apple.com:5223`），不依赖静态 token。
- 支持 Apple ID / iCloud 登录、iCloud 空间加载及原生 2FA 推送弹窗通知。

### 3. 本机生成 Apple ID 2FA 验证码（Self-2FA）
- 通过本机 anisette 服务 `/login_code` 接口在本地派生真实 6 位验证码，替代非 SEP 环境下会失败的 `adid` 调用。
- 「设置 → 获取验证码」与网页登录时的原生「允许 / 不允许 + 6 位验证码」弹窗均可直接在本机出码，无需另一台苹果设备或短信；默认开启，可通过创建 `/private/var/hakios_sapd/disable_self_2fa` 关闭。

### 4. cpupower1 调频与 camfix2 相机稳定性
- **cpupower1 内核**：调整 CPU 调频与省电策略，降低发热与功耗。
- **camfix2 相机修复**：将 `cameracaptured` 的非活跃硬内存限额由默认 150MB（实际 152MB 致命）提高到 4310MB（实际 4312MB 非致命），并让相机缓存清理每次开机只执行一次，避免相机守护进程反复重启。

## v0.4.0 — cpupower1 + camfix2

- 下载：[v0.4.0 Release](https://github.com/3939687517/hackios-k90-annibale-release/releases/tag/v0.4.0)
  - `hackios-k90-v0.4.0.tar.gz`（约 20 MB）
  - `hackios-k90-v0.4.0.tar.gz.sha256`
  - 压缩包 SHA256：`21ec4dcee199f7f1f6e942ed040e0766bc27ded2040a17802b903925813cb806`

### 本版改动
- **cpupower1 内核**：调整 CPU 调频与功耗策略（`mach.development.bcm2837`）。
- **camfix2 相机修复**：
  - 修正 `cameracaptured` 的 Jetsam 限额（`ActiveSoftMemoryLimit` / `InactiveHardMemoryLimit` / `InactiveSoftMemoryLimit` 均为 4310，实际限额 4312MB 且非致命），避免后台休眠因 150MB 默认硬限被反复杀掉。
  - 更新 `libannibale-media.dylib`：每次开机只清理一次 volatile 相机缓存并做防御性提额，减少启动初期 Metal 管线编译导致的内存峰值。

### 使用方式
1. 下载并解压 `hackios-k90-v0.4.0.tar.gz`。
2. 按包内 `README.md` 说明准备 `root.apfs`（IPSW 提取的原始 rootfs 镜像）。
3. 运行 `python3 upgrade.py`（会自动应用 `overlay/` 与 `JETSAM_OVERRIDES` 并生成可刷入的 `boot-ios.img`），再用 `flash.py` 刷入。

本仓库 `release/v0.4.0/` 保存了对应的打包与刷机脚本（不含 `payload/` 编译二进制，二进制请从 Release 压缩包获取）。

## 上游项目
基于开源项目 [iola1999/hackios-redmi-k90-annibale](https://github.com/iola1999/hackios-redmi-k90-annibale) 的二次修改与优化。
