# hackiOS K90（annibale）功能包 v0.4.0（hackiOS v0.3.11 + fp100 基线）—— App Store / 消息推送 / 短信验证码

面向 **已经成功刷入 hackiOS（REDMI K90 / annibale，iOS 26.6.2 23G90 基线）**，但还没有以下能力的设备：

- **App Store 正常下载/安装应用**（含未获取过的应用）：内核按页 FairPlay 解密 + 本地 anisette + App Store/installd/amfid 等进程注入
- **消息推送（APNs）与 Apple ID / iCloud 登录**：本机签发 APNs 客户端证书，apsd 独立直连 `courier.push.apple.com:5223`，账号/NAC 桥接
- **接收网站短信验证码**：配合本包内核的基带桥（QMUX/QMI 服务等待、USB 恢复等 v0.3.11 基线修复），基带正常启动后短信收发可用

> 本包 **不重刷整个系统、不清数据**：保留你手机 root.apfs 里原有的基带/蓝牙/相机/传感器固件，只叠加功能栈与配置，并用补丁内核重新封装 `boot-ios.img` 刷入 iOS（xnuloader）所在的 boot 槽位。
>
> 本版基线为 **上游 hackiOS v0.3.11（内核 + 用户态）+ fp100**：包含 v0.3.10/0.3.11 上游更新（RootHide/ldid、KofN/ACM、Sileo /bin、Irisin、图形优化等），以及以下增量修复：
>
> - **fp96**：升级后数据卷 `st_dev` 变化时，开机扫描会把旧缓存条目重新绑定到实时设备号（同时 clean 缓存指纹不再比较 `dev`），避免以前安装的旧 App 打开即闪退；
> - **fp97**：launchd 缓存补入 `wiki.qaq.irisind.plist`；
> - **fp100**：修复 App Store 商店页应用图标显示为直角方块的问题——把 `amp-api` 中 `Placeholder.mill` 占位 `iconArtwork` 整块替换为真实 `artwork`，并对 `mzstatic` 的 AppIcon 图片响应加圆角 alpha 遮罩后重编码返回（Apple CDN 原始 HEIC 无 alpha，圆角原本由客户端遮罩产生）；
> - **cpupower1 + camfix2（本次合入）**：内核采用 `cpupower1` 省电档（`power_profile=0`，降低高负载发热与功耗）；同时修复 `cameracaptured` 因 150MB 非活跃硬内存限额（内核实际 152MB FATAL）在启动枚举流属性后反复被 `EXC_RESOURCE` 杀死、每约 19.7 秒重启一次的问题——把它的非活跃内存上限显式调整为 4310MB，并将 `libannibale-media.dylib` 的相机属性缓存清理改为每次开机只清一次。



---

## 一、包内内容

| 路径                                                                                                                                                                                                                                                      | 说明                                                                                                                                                                                      |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `upgrade.py`                                                                                                                                                                                                                                            | 一键升级脚本：解开你的 `root.apfs` → 叠加功能栈与配置 → 重新打包 → 用你的 `wifi-mac` 封装 `boot-ios.img`；加 `--flash` 可直接刷入                                                                                          |
| `flash.py`                                                                                                                                                                                                                                              | 自动识别 iOS 所在槽位并刷入 `boot-ios.img`（刷入前校验 loader 镜像头，避免误刷 Android 的 boot 分区）                                                                                                                |
| `overlay/bin/redwood_*`                                                                                                                                                                                                                                 | `redwood_anisetted`（本地 anisette 服务 :6969）、`redwood_fpdec`（开机扫描+向 `/dev/hakios_fp` 注册加密二进制）、`redwood_nacd`（本机 NAC/APNs 证书签发服务 :19836）、`redwood-enable`、`redwood-probe`、`redwood_bio_ctl` |
| `overlay/lib/libredwood26_*.dylib`                                                                                                                                                                                                                      | 注入库：`store`（App Store / apsd / akd / accountsd 等，fp100：修复商店页图标占位图与圆角遮罩）、`ne`（nehelper）、`fp`（installd 等）、`oa`（online-auth-agent）                                                         |
| `overlay/LaunchDaemons/com.redwood.*.plist`                                                                                                                                                                                                             | 两个守护进程的 launchd 任务                                                                                                                                                                      |
| `overlay/Applications/`、`overlay/bin/annibale-*`、`overlay/bin/trollstorehelper`、`overlay/lib/libannibale*.dylib`、`overlay/lib/AnnibaleMetal.bundle/`、`overlay/share/AnnibaleControl.ipa`、`overlay/LaunchDaemons/wiki.qaq.irisind.plist`、`overlay/etc/*` | 上游 v0.3.11 相对 v0.3.9 更新的 13 个文件 + 新增的 1 个 Irisin daemon（另含 `etc/inject.conf`、`etc/rc.jobs` 的 v0.3.11 版本），旧版本 root 叠加后与 v0.3.11 基线一致                                                     |
| `overlay.modes`                                                                                                                                                                                                                                         | overlay 每个文件的权限清单（Windows 无 POSIX 权限位，打包时据此还原 0755/0644）                                                                                                                                |
| `payload/kernel.bin`                                                                                                                                                                                                                                    | 补丁内核（上游 v0.3.11 内核源码 + hakios FairPlay `/dev/hakios_fp` + 按页解密钩子 + `redwood_nacd` W^X 放行 + fp96；本次更新为 **cpupower1** 省电档编译版本） |
| `payload/flashboot.apfs`、`payload/loader-shell.img`                                                                                                                                                                                                     | 与上游 v0.3.11 一致的引导组件                                                                                                                                                                     |
| `tools/`                                                                                                                                                                                                                                                | 解包/重打包 APFS、封装与重签引导镜像所需的 Python 工具（来自上游 v0.3.11 发布包，MIT，含 Windows 兼容修正）                                                                                                                 |

脚本替你做的配置改动（幂等，可重复执行）：

1. 用 `overlay/` 覆盖上游 v0.3.11 基线文件（含 `etc/inject.conf`、`etc/rc.jobs` 的 v0.3.11 版本）与 redwood 用户态栈（`redwood_fpdec` 为 fp96 版、`libredwood26_store.dylib` 为 fp100 版）
2. `etc/inject.conf` 追加 4 行注入配置（store / ne / fp / oa）
3. `etc/rc.jobs` 追加 `/annibale/bin/redwood-enable &`
4. `LaunchDaemons/` 增加 `com.redwood.anisetted.plist`、`com.redwood.nacd.plist`（以及 v0.3.11 的 `wiki.qaq.irisind.plist`）
5. `xpc/launchd.plist`（launchd 缓存）同步注册上述 daemon；并把 `online-auth-agent` 开机在线校验的 `Delay` 从 120 秒改为 1 秒
6. `LaunchDaemons/com.apple.jetsamproperties*.plist` 为 redwood 与云服务提升内存上限（避免被 jetsam 杀），并把 `com.apple.cameracaptured` 的非活跃内存上限设为 4310MB（覆盖全局默认 6MB 硬限额，避免启动枚举流后循环重启）；`overlay/lib/libannibale-media.dylib` 同步覆盖为每次开机只清理一次相机属性缓存的版本
7. 不修改 `/private/var` 数据卷；不动你原有的设备固件文件

---

## 二、准备

需要电脑上有你**首次刷机时生成的**两个文件（在你当时执行 `assemble.py build` 的输出目录里，默认 `out/`）：

- `out/root.apfs` —— 你的根镜像（含本机固件）
- `out/wifi-mac.txt` —— 本机出厂 Wi-Fi MAC（18 字节文本）

如果已经删了构建目录，用你手头任意一份上游原始发布包重新 `assemble.py build` 一次即可（参数与首次刷机相同，**只会在电脑上重新生成文件，不会动手机里的数据**），生成的 `out/root.apfs` 就是输入。

> ⚠️ 请只用**自己手机**生成的 `root.apfs` 和 `wifi-mac.txt`。用别人的 `wifi-mac` 会导致 Wi-Fi 异常；用别人的 `root.apfs` 可能带来基带/相机固件不匹配。

环境：**macOS、Linux 或 Windows 10/11**，Python 3.10+，无需 7-Zip，也无需重新下载 IPSW。Windows 上不需要管理员权限或开发者模式（脚本不依赖 NTFS 符号链接与 POSIX 权限位，权限/属主/符号链接由打包时的 manifest 在镜像内还原，三个平台生成的 `root.apfs` / `boot-ios.img` 字节一致）。

---

## 三、使用步骤

### 1. 解压并运行升级脚本

macOS / Linux：

```sh
tar xzf hackios-k90-v0.4.0.tar.gz
cd hackios-k90-v0.4.0
python3 upgrade.py \
  --root /path/to/your/out/root.apfs \
  --wifi-mac-file /path/to/your/out/wifi-mac.txt \
  -o out-v0.4.0
```

Windows（PowerShell 或 cmd，用系统自带的 `tar` 解压）：

```powershell
tar -xzf hackios-k90-v0.4.0.tar.gz
cd hackios-k90-v0.4.0
py -3 upgrade.py --root C:\path\to\your\out\root.apfs --wifi-mac-file C:\path\to\your\out\wifi-mac.txt -o out-v0.4.0
```

> Windows 提示：若 `%TEMP%` 路径很长/含特殊字符导致报错，可加 `--work C:\k90w` 指定一个短而简单的中间目录（路径中不要有 `,` 或 `=`，这是打包工具的参数分隔符）。

约 10 秒完成，得到：

- `out-v0.4.0/root.apfs`（叠加后的根镜像）
- `out-v0.4.0/boot-ios.img`（可直接刷入的引导镜像）

期望看到的最后几行类似 `boot-ios.img: ... 100663296 bytes, SHA-256 ...`。

|                                                                                                              |   |                                                 |
| ------------------------------------------------------------------------------------------------------------ | - | ----------------------------------------------- |
| 也可以在第 1 步的命令末尾直接加 `--flash`（例如 `python3 upgrade.py ... --flash`），生成后直接自动识别槽位并刷入；`--flash` 同样支持 \`--slot auto | a | b`、`--serial`、`--fastboot`、`-y`、`--no-reboot\`。 |

### 2. 刷入 iOS 所在的 boot 槽位（自动识别，推荐）

iOS（hackiOS loader）在 A/B 双槽位中**固定占其中一个槽位**，另一个槽位留给 Android；不同机器首次安装时的选择可能不同，**不要盲目写死 `boot_a`**（否则可能覆盖 Android 的 boot 分区）。本包提供 `flash.py` 自动识别并刷入：

```sh
python3 flash.py out-v0.4.0/boot-ios.img
```

Windows 上把 `python3` 换成 `py -3`（若 `fastboot` 不在 PATH 中，加 `--fastboot C:\path\to\fastboot.exe`）。

工作原理与安全保护：

- **刷入前自检镜像**：确认传入的是 hackiOS loader 引导镜像（`ANDROID!` 头 + gzip kernel 特征），不是普通文件或 Android boot 镜像。
- **手机处于 `xnuloader` fastboot**（`fastboot devices` 串口显示 `xnuloader`）：脚本读取 xnuloader 启动日志里按镜像头扫描出的 `loader_slot`，100% 精确，无需确认提示。若此时是**纯 loader 驻留**（没有运行中的内核），直接由 xnuloader 刷入（它会二次拒绝写入非 loader 槽位并自动同步 GPT 激活状态）；若此时 **iOS 正在运行**（Native USB 驻留 fastboot，loader 为保护存储会拒绝 `flash:`），脚本会自动执行 `reboot-bootloader` 切到 LK fastboot，沿用已读到的精确 `loader_slot` 完成 `flash` + `set_active` + `reboot`。
- **手机处于 LK 原生 fastboot**（串口如 `8f343ef4`，`getvar product` 不是 `xnuloader`）：用 `getvar current-slot` 推断目标槽位，执行 `flash boot_<槽位>` → `set_active <槽位>` → `reboot`。因为 `current-slot` 反映当前 GPT 活跃槽位（若你刚启动过 Android，它可能是 Android 的槽位），脚本会**打印目标分区并等你输入 `y` 确认**后才写入；自动化脚本可加 `-y` 跳过确认。
- 常用参数：`--slot a` 或 `--slot b`（手动指定槽位，跳过自动识别）、`--serial <串口>`（多台设备时指定）、`--no-reboot`（刷完不重启）、`--dry-run`（只检测并打印将执行的命令，不写入）。可先运行 `python3 flash.py out-v0.4.0/boot-ios.img --dry-run` 查看检测结果。

如果你想完全手动用 fastboot 命令（`fastboot.exe` 命令相同）：

```sh
fastboot devices
# 先用 flash.py --dry-run 确认槽位，或确认 iOS 在 boot_a 后执行：
fastboot -s <串口> flash boot_a out-v0.4.0/boot-ios.img
fastboot -s <串口> set_active a
fastboot -s <串口> reboot
```

> 若设备当前停在 `xnuloader` 的 fastboot（串口显示 `xnuloader`），直接用上面的 `flash.py` 刷入即可，不必 `reboot-bootloader`；手动 LK 命令则先 `fastboot -s xnuloader reboot-bootloader` 等几秒，再对新的串口执行。

### 3. 重启后验证

1. 重启进入 iOS，解锁进入桌面。
2. **第一次解锁后等 10–60 秒**（首次开机扫描会建立缓存并注册加密二进制；之后每次开机约 1–2 秒完成，由 `redwood_fpdec` 完成）。
3. 打开 **App Store** → 登录 Apple ID → 下载/获取应用（包括之前没获取过的应用）。
4. 推送/短信：登录 Apple ID / iCloud 后，可在联网状态下测试通知推送与短信验证码接收（短信依赖基带正常上线，见下方说明）。

可选的自检（通过 `annsh` 或日志）：

- `/dev/hakios_fp` 存在（可用 `ls -l /dev/hakios_fp`）
- `/private/var/log/redwood_fpdec.log` 有 `trigger=boot ... rc=0 ... errors=0`
- `/private/var/tmp/fpdec_boot_timing.txt` 有本次开机耗时
- `/private/var/log/redwood_anisetted.log` 显示监听 127.0.0.1:6969

### 4. 回退

把**你之前能正常开机的 `boot-ios.img`** 刷回 iOS 所在槽位即可（同样支持自动识别槽位）：

```sh
python3 flash.py /path/to/old/boot-ios.img
```

或手动执行（把 `<槽位>` 换成 iOS 所在槽位）：

```sh
fastboot -s <串口> flash boot_<槽位> /path/to/old/boot-ios.img
fastboot -s <串口> set_active <槽位>
fastboot -s <串口> reboot
```

数据分区 `/private/var` 不受影响，无需清除数据。

---

## 四、常见问题

- **刷完第一次打开第三方 App 弹「无法验证 App，需要互联网连接」**：这是首次启动时 `redwood_fpdec` 还在注册解密记录（或网络尚未就绪）导致的，等解锁后 1 分钟左右再打开即可；不是功能失效。若仍失败，锁屏再解锁或重启后稍等再试。
- **App Store 第一次点"获取"提示付款/弹窗失败**：系统会自动重试，再点一次即可（上游已知现象）。
- **蜂窝信号/短信不来**：基带（MPSS）偶发启动握手失败是上游已知问题，重开机一次即可恢复；请确认刷机后状态栏有蜂窝信号再测短信验证码。
- **Wi-Fi 异常**：多半是 `wifi-mac.txt` 不对，请用自己 Android 系统的 `wlan0` 出厂地址（`ethtool -P wlan0`）重新生成。
- **升级后以前安装的旧 App 打开就闪退**：v0.3.11 数据卷 `st_dev` 会变化，旧缓存若仍按旧设备号注册，内核匹配不到会直接杀进程；本包已含 fp96 修复（注册时用实时 `st_dev` 重绑定并在诊断里输出 `dev_rebind`），刷入后首次解锁等扫描完成即可，无需重装 App。
- **能不能给别人用？** 可以分享本压缩包，但每个人必须用**自己手机的** `root.apfs` 和 `wifi-mac.txt` 各自运行 `upgrade.py` 生成并刷入自己的 `boot-ios.img`；不要直接分发你生成的 `boot-ios.img`。

---

## 五、说明与致谢

- 内核与用户态基于 [iola1999/hackios-redmi-k90-annibale](https://github.com/iola1999/hackios-redmi-k90-annibale)（v0.3.11）与 `GIT-LINCC/nx789j-hakios-ios26` 的 redwood FairPlay / NAC / APNs 实现（MIT），详见 `tools/` 与上游许可证。
- 本包依赖的能力：`/dev/hakios_fp` 按页透明解密、本地 :6969 anisette、本地 :19836 NAC/APNs 证书签发、App Store / apsd / installd 注入、开机 fpdec 扫描优化（fp96：实时 `st_dev` 重绑定 + clean 缓存指纹去掉 `dev`；含 v0.3.11 内核对基带服务的等待修复）、App Store 图标修复（fp100：真实 artwork 替换 + 圆角 alpha 遮罩）。
