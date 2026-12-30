#!/usr/bin/env bash
set -euo pipefail

MODE="config"
if [[ "${1:-}" == "--seed" ]]; then
  MODE="seed"
  shift
fi

CONFIG_FILE="${1:-.config}"

if [[ ! -f "$CONFIG_FILE" ]]; then
  echo "ERROR: OpenWrt config file not found: $CONFIG_FILE" >&2
  exit 1
fi

errors=0

require_y() {
  local sym="$1"
  if ! grep -qxF "${sym}=y" "$CONFIG_FILE"; then
    echo "FAIL: Expected ${sym}=y in ${CONFIG_FILE}" >&2
    errors=$((errors + 1))
  fi
}

require_line() {
  local line="$1"
  if ! grep -qxF "$line" "$CONFIG_FILE"; then
    echo "FAIL: Expected ${line} in ${CONFIG_FILE}" >&2
    errors=$((errors + 1))
  fi
}

forbid_enabled() {
  local sym="$1"
  if grep -Eq "^${sym}=(y|m)$" "$CONFIG_FILE"; then
    echo "FAIL: Forbidden symbol ${sym} is enabled in ${CONFIG_FILE}" >&2
    errors=$((errors + 1))
  fi
}

echo "Verifying OpenWrt .config at ${CONFIG_FILE} (mode=${MODE})..."

# 1. Target & single device profile
require_y "CONFIG_TARGET_qualcommax"
require_y "CONFIG_TARGET_qualcommax_ipq50xx"
require_y "CONFIG_TARGET_qualcommax_ipq50xx_DEVICE_cmcc_rax3000q"
forbid_enabled "CONFIG_TARGET_MULTI_PROFILE"

# 2. Image types (initramfs + squashfs)
require_y "CONFIG_TARGET_ROOTFS_INITRAMFS"
require_y "CONFIG_TARGET_ROOTFS_SQUASHFS"

# 3. ath11k low-RAM smallbuffers variant + firmware + BDF (regular kmod-ath11k must stay off)
require_y "CONFIG_PACKAGE_kmod-ath11k-smallbuffers"
require_y "CONFIG_PACKAGE_kmod-ath11k-ahb"
require_y "CONFIG_PACKAGE_ath11k-firmware-ipq5018-qcn6122"
require_y "CONFIG_PACKAGE_ipq-wifi-cmcc_rax3000q"
forbid_enabled "CONFIG_PACKAGE_kmod-ath11k"

# 4. Full wpad-mbedtls only (no slim/conflicting wpad variants, no OpenSSL double-TLS bloat)
require_y "CONFIG_PACKAGE_wpad-mbedtls"
for variant in \
  CONFIG_PACKAGE_wpad \
  CONFIG_PACKAGE_wpad-basic \
  CONFIG_PACKAGE_wpad-basic-mbedtls \
  CONFIG_PACKAGE_wpad-basic-openssl \
  CONFIG_PACKAGE_wpad-basic-wolfssl \
  CONFIG_PACKAGE_wpad-mini \
  CONFIG_PACKAGE_wpad-mesh-mbedtls \
  CONFIG_PACKAGE_wpad-mesh-openssl \
  CONFIG_PACKAGE_wpad-mesh-wolfssl \
  CONFIG_PACKAGE_wpad-openssl \
  CONFIG_PACKAGE_wpad-wolfssl \
  CONFIG_PACKAGE_libopenssl; do
  forbid_enabled "$variant"
done

# 5. Atomic HTTPS LuCI, ZRAM, diagnostics, and maintenance packages
require_y "CONFIG_PACKAGE_luci-mod-admin-full"
require_y "CONFIG_PACKAGE_luci-theme-bootstrap"
require_y "CONFIG_PACKAGE_luci-app-package-manager"
require_y "CONFIG_PACKAGE_uhttpd"
require_y "CONFIG_PACKAGE_uhttpd-mod-ubus"
require_y "CONFIG_PACKAGE_libustream-mbedtls"
require_y "CONFIG_PACKAGE_px5g-mbedtls"
require_y "CONFIG_PACKAGE_rpcd-mod-rrdns"
require_y "CONFIG_LUCI_LANG_zh_Hans"
require_y "CONFIG_PACKAGE_luci-i18n-base-zh-cn"
require_y "CONFIG_PACKAGE_iw-full"
require_y "CONFIG_PACKAGE_iwinfo"
require_y "CONFIG_PACKAGE_zram-swap"
require_y "CONFIG_PACKAGE_kmod-zram"
require_y "CONFIG_PACKAGE_openssh-sftp-server"
require_y "CONFIG_PACKAGE_uboot-envtools"

# 6. Optional ccache verification when CI enables use_ccache
if [[ "${EXPECT_CCACHE:-false}" == "true" ]]; then
  require_y "CONFIG_DEVEL"
  require_y "CONFIG_CCACHE"
fi

# 7. Native version branding & build signature (no LuCI/base-files source patches)
require_y "CONFIG_IMAGEOPT"
require_y "CONFIG_VERSIONOPT"
require_line 'CONFIG_VERSION_MANUFACTURER="SHD-ISAC"'
require_line 'CONFIG_VERSION_MANUFACTURER_URL="https://github.com/SHD-ISAC/OpenWrt-RAX3000Q"'
require_line 'CONFIG_VERSION_HOME_URL="https://github.com/SHD-ISAC/OpenWrt-RAX3000Q"'
forbid_enabled "CONFIG_VERSION_FILENAMES"
forbid_enabled "CONFIG_VERSION_CODE_FILENAMES"

if [[ "$MODE" != "seed" && "${EXPECT_VERSION_CODE:-true}" == "true" ]]; then
  vc_count="$(grep -c '^CONFIG_VERSION_CODE=' "$CONFIG_FILE" || true)"
  if [[ "$vc_count" -ne 1 ]]; then
    echo "FAIL: Expected exactly 1 CONFIG_VERSION_CODE line in ${CONFIG_FILE}, found ${vc_count}" >&2
    errors=$((errors + 1))
  elif ! grep -Eq '^CONFIG_VERSION_CODE="[^"'\'',\\&]+ / SHD-ISAC-[0-9]{2}\.[0-9]{2}\.[0-9]{2}-[0-9]{2}\.[0-9]{2}\.[0-9]{2}"$' "$CONFIG_FILE"; then
    echo "FAIL: Malformed CONFIG_VERSION_CODE in ${CONFIG_FILE} (expected '<rev> / SHD-ISAC-YY.MM.DD-HH.MM.SS')" >&2
    errors=$((errors + 1))
  fi
fi

# 8. Strictly forbid usteer, LuCI firewall metapackages, router/firewall/USB/ext4 bloat, and heavy plugins
for unwanted in \
  CONFIG_PACKAGE_usteer \
  CONFIG_PACKAGE_luci-app-usteer \
  CONFIG_PACKAGE_luci-i18n-usteer-zh-cn \
  CONFIG_PACKAGE_luci \
  CONFIG_PACKAGE_luci-ssl \
  CONFIG_PACKAGE_luci-light \
  CONFIG_PACKAGE_luci-app-firewall \
  CONFIG_PACKAGE_luci-proto-ppp \
  CONFIG_PACKAGE_firewall4 \
  CONFIG_PACKAGE_nftables \
  CONFIG_PACKAGE_kmod-nft-offload \
  CONFIG_PACKAGE_dnsmasq \
  CONFIG_PACKAGE_odhcpd-ipv6only \
  CONFIG_PACKAGE_ppp \
  CONFIG_PACKAGE_ppp-mod-pppoe \
  CONFIG_PACKAGE_kmod-usb3 \
  CONFIG_PACKAGE_kmod-usb-dwc3 \
  CONFIG_PACKAGE_kmod-usb-dwc3-qcom \
  CONFIG_PACKAGE_e2fsprogs \
  CONFIG_PACKAGE_kmod-fs-ext4 \
  CONFIG_PACKAGE_losetup \
  CONFIG_PACKAGE_luci-app-passwall \
  CONFIG_PACKAGE_luci-app-homeproxy \
  CONFIG_PACKAGE_luci-app-openclash \
  CONFIG_PACKAGE_luci-app-samba4 \
  CONFIG_PACKAGE_luci-app-wol \
  CONFIG_PACKAGE_dockerd; do
  forbid_enabled "$unwanted"
done

if (( errors > 0 )); then
  echo "Verification FAILED with ${errors} error(s)." >&2
  exit 1
fi

echo "Verification PASSED: all required CMCC RAX3000Q/QY options are active."
