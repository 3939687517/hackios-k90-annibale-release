# HackiOS Redmi K90 (annibale) — Public Releases

本仓库用于公开发布 Redmi K90（代号 `annibale`）的 HackiOS 固件包与打包/刷机脚本。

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
