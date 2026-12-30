# OpenWrt CI for CMCC RAX3000-Q / RAX3000-QY (qualcommax/ipq50xx)

基于 **OpenWrt 官方主线（`openwrt/openwrt` `main`）** 的中国移动 **CMCC RAX3000-Q / RAX3000-QY**（IPQ5000/5018 + QCN6102/6122，256 MiB RAM / 128 MiB NAND）纯净固件自编译仓库。定位为**主路由 AP8220 下的纯有线回程 Dumb AP**，支持完整 **WPA2/WPA3 混合模式（`sae-mixed`）** 与 **802.11k/v/r 漫游**。

> 旧版 32 位 NWrt QSDK 12.2 固件与 U-Boot/MIBIB 备份保留在 [SHD-ISAC/RAX3000QY-OpenWrt](https://github.com/SHD-ISAC/RAX3000QY-OpenWrt)，本仓库不改动旧仓库。

## 硬件与分区前提

- **闪存芯片**：东芯 **Dosilicon `DS35M1GA`**（`0xe5 / 0x21`，128 MiB，2048 B page，64 B OOB，128 KiB erase）。本仓库通过 `patches/0001-generic-add-dosilicon-ds35m1ga-support.patch`（精简自 `openwrt/openwrt#27474`）补齐驱动，QPIC 控制器自动选用 ECC4。
- **分区布局**：适配 **NWrt 110 MiB 单分区 MIBIB**（仅存在 `rootfs`，无 `rootfs_1`）：
  - `mtd13`：`0:ART`（`0x0780000`，1 MiB，无线校准数据，**严禁覆盖**）
  - `mtd15`：`rootfs`（`0x0900000`，`0x6e00000` / 110 MiB）
  - 本仓库 `patches/0004-qualcommax-rax3000q-single-rootfs-sysupgrade.patch` 移除了上游 `platform.sh` 中依赖 `rootfs_1` 的 `elecom_upgrade_prepare`，使单分区环境下可正常 `sysupgrade`。
- **U-Boot 与 FIT**：保持官方 `DEVICE_DTS_CONFIG := config@mp02.1`，与现役 NWrt 固件 FIT 头部一致。

## 仓库结构

- `.github/workflows/build-rax3000q.yml`：仅 `workflow_dispatch` 手动触发（无定时任务）；第三方 Actions 锁定 40 位 Commit SHA；默认只上传 Artifact（`publish_release: false`），支持可选发布 Release 与 `ccache`。
- `patches/`：
  - `0001-generic-add-dosilicon-ds35m1ga-support.patch`：Dosilicon `DS35M1GA` SPI NAND 支持（精简自 `openwrt/openwrt#27474`，已适配 `main` 上下文）。
  - `0002-mac80211-ath11k-add-smallbuffers-variant.patch`：Rebase 自 `openwrt/openwrt#21495` 的 `kmod-ath11k-smallbuffers` 低内存变体（补丁编号避让为 `960-`，适配 `+kmod-mac80211`）。
  - `0003-qualcommax-enable-cmcc-rax3000q-wifi-and-bdf.patch`：启用 DTS 双频无线并设 `qcom,ath11k-fw-memory-mode = <2>`，补充 `ipq50xx.mk` 依赖、`ipq-wifi-cmcc_rax3000q` 注册及 `11-ath11k-caldata`（`0x1000` / `0x26800`，长度 `0x20000`，调用 `ath11k_remove_regdomain`）。
  - `0004-qualcommax-rax3000q-single-rootfs-sysupgrade.patch`：适配 NWrt 110 MiB 单分区 `rootfs` 在线升级。
- `scripts/pack-bdf.py`：**零闭源二进制入库**。构建时从锁定的 `SHD-ISAC/RAX3000QY-OpenWrt` Commit SHA（`7cc64ad0...`）提取 `bdwlan.b24` 与 `bdwlan.b60`，强制校验完整 64 位 SHA256 后，现场编码并回读验证 `board-cmcc_rax3000q.ipq5018` 与 `board-cmcc_rax3000q.qcn6122`。
- `config/rax3000q.seed`：256 MiB 纯 Dumb AP 深度瘦身选包（`kmod-ath11k-smallbuffers` + `wpad-mbedtls` + `zram-swap` + 原子化 HTTPS LuCI 组件：`luci-mod-admin-full` + `luci-theme-bootstrap` + `luci-app-package-manager` + `uhttpd` + `uhttpd-mod-ubus` + `libustream-mbedtls` + `px5g-mbedtls` + `rpcd-mod-rrdns` + 中文包 + `iw-full` + `openssh-sftp-server` + `uboot-envtools`；因上游 `luci-light` 强制依赖 `+luci-app-firewall` 与 `+luci-proto-ppp`，故禁用 `luci`/`luci-ssl`/`luci-light` 元包以彻底剔除 `firewall4`、`nftables`、`ppp` 及 `usteer`、`dnsmasq`、`odhcpd-ipv6only`、`libopenssl`、`kmod-usb3`、`e2fsprogs`）。
- `scripts/verify-config.sh`：`make defconfig` 后的强校验门禁（支持 `--seed` 静态自测）。

## 深度瘦身与首次刷入注意事项

1. **无 DHCP 服务（已移除 `dnsmasq`）**：首次刷入（或 `sysupgrade -n`）重启后路由器不会自动下发 IP，请将电脑网口手动设为静态 IP **`192.168.1.2/24`**，浏览器访问 **`https://192.168.1.1`**（或 `http://192.168.1.1` / SSH `root@192.168.1.1`），随后按 Dumb AP 拓扑改配 LAN 为静态 IP 或 DHCP 客户端并接入主路由 AP8220。
2. **手动固定 MAC 地址**：原厂 `0:ART` 分区头部为全 `0xFF`，且两处校准块（`0x1000` / `0x26800`）含相同的高通占位 MAC（`00:03:7f:12:34:56`）。刷入后建议在 `/etc/config/network` 与 `/etc/config/wireless` 中手动指定独立的本地管理或机身贴纸 `macaddr`，避免网口与双频无线地址冲突或随机化。
3. **安全刷机与救砖**：
   - 刷机前务必通过现役 SSH 备份 `mtd0`–`mtd14` 至电脑本地（尤其 **`0:ART`**、`0:MIBIB`、`0:APPSBL`、`0:APPSBLENV`），不要将个人备份与真实 MAC 上传至公开仓库。
   - 若持有 TTL（115200 8N1），建议先通过 `tftpboot` + `bootm` 试跑 `initramfs-uImage.itb` 验证双频 Wi-Fi、网口与内存余量，再落盘 `squashfs-factory.ubi`。
   - 现役 NWrt U-Boot 支持按住 Reset 上电进入 `192.168.1.1` Web 恢复界面；若兜底选中 `config@mp05.1`，在 U-Boot 或 SSH 设置 `fw_setenv config_name config@mp02.1` 即可。

## 原生版本署名

沿用 OpenWrt 原生 `CONFIG_IMAGEOPT=y` + `CONFIG_VERSIONOPT=y`，构建时动态注入 `CONFIG_VERSION_CODE="<rev> / SHD-ISAC-YY.MM.DD-HH.MM.SS"`（北京时间），**不修改 `feeds/luci` 或 `package/base-files` 源码**，且显式禁用 `CONFIG_VERSION_FILENAMES` / `CONFIG_VERSION_CODE_FILENAMES` 保持镜像文件名稳定。
