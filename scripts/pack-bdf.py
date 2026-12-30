#!/usr/bin/env python3
"""Extract RAX3000Q/QY BDF blobs from the pinned NWrt image and pack ath11k board-2.bin.

No proprietary binaries are stored in this repository. At CI build time, this script:
  1. Verifies the pinned NWrt factory image SHA256 (or downloads it via curl).
  2. Unpacks the UBI 'rootfs' volume (SquashFS v4 XZ) using only Python stdlib.
  3. Extracts IPQ5018/bdwlan.b24 and qcn6122/bdwlan.b60 and verifies their full SHA256.
  4. Encodes spec-compliant QCA-ATH11K-BOARD board-2.bin files matching
     ath11k_core_create_board_name() / ath11k_core_parse_bd_ie_board().
  5. Re-parses each generated board-2.bin to verify structure, names, and payload SHA256.
"""

from __future__ import annotations

import argparse
import hashlib
import lzma
import os
import struct
import sys
import urllib.request

NWRT_REPO = "SHD-ISAC/RAX3000QY-OpenWrt"
NWRT_COMMIT = "7cc64ad07d52b28e6c7600025deacb67a11c706e"
NWRT_REL_PATH = (
    "openwrt-fw/"
    "Nwrt-QSDK12.2-AP-2024-04-19-ipq50xx-ipq50xx_32-cmcc_rax3000qy-squashfs-nand-factory.bin"
)
NWRT_URL = f"https://raw.githubusercontent.com/{NWRT_REPO}/{NWRT_COMMIT}/{NWRT_REL_PATH}"
NWRT_SHA256 = "2f6e34b01539707f1023aa4b00453cafaa9af3d9e3db293e4fa4965e5f743ca6"

EXPECTED_BDFS = {
    "ipq5018": {
        "sqfs_path": ["lib", "firmware", "IPQ5018", "bdwlan.b24"],
        "size": 131072,
        "sha256": "e5603e36f125377222f28f63f7db4a73a8fccd962ded848bd37621f1a4fde04d",
        "out_name": "board-cmcc_rax3000q.ipq5018",
        "board_names": [
            "bus=ahb,qmi-chip-id=0,qmi-board-id=255,variant=CMCC-RAX3000Q",
            "bus=ahb,qmi-chip-id=0,qmi-board-id=255",
            "bus=ahb,qmi-chip-id=0,qmi-board-id=36,variant=CMCC-RAX3000Q",
        ],
    },
    "qcn6122": {
        "sqfs_path": ["lib", "firmware", "qcn6122", "bdwlan.b60"],
        "size": 131072,
        "sha256": "e36248f377b6ae2a4fddd85d458f3b12b867474cf74e30d148de022edbbbc1c2",
        "out_name": "board-cmcc_rax3000q.qcn6122",
        "board_names": [
            "bus=ahb,qmi-chip-id=0,qmi-board-id=255,variant=CMCC-RAX3000Q",
            "bus=ahb,qmi-chip-id=0,qmi-board-id=255",
            "bus=ahb,qmi-chip-id=0,qmi-board-id=96,variant=CMCC-RAX3000Q",
        ],
    },
}

ATH11K_BOARD_MAGIC = b"QCA-ATH11K-BOARD"
ATH11K_BD_IE_BOARD = 0
ATH11K_BD_IE_BOARD_NAME = 0
ATH11K_BD_IE_BOARD_DATA = 1


def align4(n: int) -> int:
    return (n + 3) & ~3


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_ubi_volume(ubi_data: bytes, target_name: str = "rootfs") -> bytes:
    pebs = [i for i in range(0, min(len(ubi_data), 0x100000), 0x1000) if ubi_data[i:i + 4] == b"UBI#"]
    if len(pebs) < 2:
        raise ValueError("Not a valid UBI image (fewer than 2 UBI# headers found)")
    peb_size = pebs[1] - pebs[0]

    vol_table: dict[int, str] = {}
    volumes: dict[int, dict[int, bytes]] = {}
    for off in range(0, len(ubi_data), peb_size):
        if ubi_data[off:off + 4] != b"UBI#":
            continue
        vid_off, data_off = struct.unpack_from(">II", ubi_data, off + 16)
        vid = ubi_data[off + vid_off:off + vid_off + 64]
        if vid[:4] != b"UBI!":
            continue
        vol_id, lnum = struct.unpack_from(">II", vid, 8)
        payload = ubi_data[off + data_off:off + peb_size]
        if vol_id == 0x7FFFEFFF:
            for idx in range(128):
                eoff = idx * 172
                if eoff + 172 > len(payload):
                    break
                reserved_pebs, _, _, _, _, name_len = struct.unpack_from(">IIIbbH", payload, eoff)
                if reserved_pebs == 0:
                    continue
                name = payload[eoff + 16:eoff + 16 + name_len].decode("ascii", errors="strict")
                vol_table[idx] = name
        else:
            volumes.setdefault(vol_id, {})[lnum] = payload

    target_id = next((vid for vid, name in vol_table.items() if name == target_name), None)
    if target_id is None:
        raise KeyError(f"UBI volume '{target_name}' not found (available: {list(vol_table.values())})")

    lebs = volumes.get(target_id, {})
    if not lebs:
        raise ValueError(f"UBI volume '{target_name}' (id={target_id}) is empty")
    return b"".join(lebs[i] for i in range(max(lebs.keys()) + 1))


class SquashFSReader:
    """Minimal SquashFS 4.0 (XZ) reader for extracting regular files."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        (
            s_magic,
            _,
            _,
            self.block_size,
            _,
            comp_id,
            _,
            _,
            _,
            s_major,
            s_minor,
        ) = struct.unpack_from("<IIIIIHHHHHH", data, 0)
        if s_magic != 0x73717368 or s_major != 4 or s_minor != 0:
            raise ValueError(f"Unsupported SquashFS header: magic=0x{s_magic:x} v{s_major}.{s_minor}")
        if comp_id != 4:
            raise ValueError(f"Expected XZ-compressed SquashFS (comp_id=4), got {comp_id}")
        (
            self.root_inode,
            _,
            _,
            _,
            self.inode_table_start,
            self.directory_table_start,
            self.fragment_table_start,
            _,
        ) = struct.unpack_from("<QQQQQQQQ", data, 32)
        self._meta_cache: dict[int, tuple[bytes, int]] = {}

    def _get_meta_bytes(self, table_start: int, blk_off: int, inner_off: int, length: int) -> bytes:
        cur = table_start + blk_off
        out = bytearray()
        skip = inner_off
        while len(out) < length:
            if cur not in self._meta_cache:
                hdr = struct.unpack_from("<H", self.data, cur)[0]
                uncomp = bool(hdr & 0x8000)
                sz = hdr & 0x7FFF
                raw = self.data[cur + 2:cur + 2 + sz]
                blk = raw if uncomp else lzma.decompress(raw)
                self._meta_cache[cur] = (blk, cur + 2 + sz)
            blk, nxt = self._meta_cache[cur]
            if skip >= len(blk):
                skip -= len(blk)
            else:
                take = min(length - len(out), len(blk) - skip)
                out.extend(blk[skip:skip + take])
                skip = 0
            cur = nxt
        return bytes(out)

    def _parse_inode(self, iref: int) -> tuple:
        blk_off = (iref >> 16) & 0xFFFFFFFF
        inner_off = iref & 0xFFFF
        itype = struct.unpack_from("<H", self._get_meta_bytes(self.inode_table_start, blk_off, inner_off, 2), 0)[0]
        if itype == 1:
            b = self._get_meta_bytes(self.inode_table_start, blk_off, inner_off, 32)
            start_block, _, file_size, offset, _ = struct.unpack_from("<IIHHI", b, 16)
            return ("dir", start_block, offset, file_size)
        if itype == 8:
            b = self._get_meta_bytes(self.inode_table_start, blk_off, inner_off, 40)
            _, file_size, start_block, _, _, offset, _ = struct.unpack_from("<IIIIHHI", b, 16)
            return ("dir", start_block, offset, file_size)
        if itype == 2:
            b = self._get_meta_bytes(self.inode_table_start, blk_off, inner_off, 32)
            blocks_start, frag_idx, frag_off, file_size = struct.unpack_from("<IIII", b, 16)
            nblks = (file_size // self.block_size) if frag_idx != 0xFFFFFFFF else ((file_size + self.block_size - 1) // self.block_size)
            bsizes = struct.unpack_from(f"<{nblks}I", self._get_meta_bytes(self.inode_table_start, blk_off, inner_off + 32, nblks * 4), 0) if nblks else ()
            return ("file", blocks_start, frag_idx, frag_off, file_size, bsizes)
        if itype == 9:
            b = self._get_meta_bytes(self.inode_table_start, blk_off, inner_off, 56)
            blocks_start, file_size, _, _, frag_idx, frag_off, _ = struct.unpack_from("<QQQIIII", b, 16)
            nblks = (file_size // self.block_size) if frag_idx != 0xFFFFFFFF else ((file_size + self.block_size - 1) // self.block_size)
            bsizes = struct.unpack_from(f"<{nblks}I", self._get_meta_bytes(self.inode_table_start, blk_off, inner_off + 56, nblks * 4), 0) if nblks else ()
            return ("file", blocks_start, frag_idx, frag_off, file_size, bsizes)
        raise ValueError(f"Unsupported SquashFS inode type: {itype}")

    def _list_dir(self, iref: int) -> list[tuple[str, int]]:
        info = self._parse_inode(iref)
        if info[0] != "dir":
            raise ValueError("Expected directory inode")
        _, start_block, offset, file_size = info
        raw = self._get_meta_bytes(self.directory_table_start, start_block, offset, max(0, file_size - 3))
        pos = 0
        entries: list[tuple[str, int]] = []
        while pos + 12 <= len(raw):
            count, sblk, _ = struct.unpack_from("<III", raw, pos)
            pos += 12
            for _ in range(count + 1):
                eoff, _, _, esize = struct.unpack_from("<HhHH", raw, pos)
                pos += 8
                name = raw[pos:pos + esize + 1].decode("ascii", errors="strict")
                pos += esize + 1
                entries.append((name, (sblk << 16) | eoff))
        return entries

    def read_path(self, parts: list[str]) -> bytes:
        iref = self.root_inode
        for part in parts:
            children = dict(self._list_dir(iref))
            if part not in children:
                raise FileNotFoundError(f"Path not found in SquashFS: {'/'.join(parts)} (missing '{part}')")
            iref = children[part]
        info = self._parse_inode(iref)
        if info[0] != "file":
            raise ValueError(f"Not a regular file in SquashFS: {'/'.join(parts)}")
        _, blocks_start, frag_idx, frag_off, file_size, bsizes = info
        out = bytearray()
        cur = blocks_start
        for bs in bsizes:
            uncomp = bool(bs & (1 << 24))
            sz = bs & 0xFFFFFF
            if sz == 0:
                out.extend(b"\x00" * self.block_size)
            else:
                raw = self.data[cur:cur + sz]
                out.extend(raw if uncomp else lzma.decompress(raw))
                cur += sz
        if frag_idx != 0xFFFFFFFF and len(out) < file_size:
            meta_ptr = struct.unpack_from("<Q", self.data, self.fragment_table_start + (frag_idx // 512) * 8)[0]
            fentry = self._get_meta_bytes(meta_ptr, 0, (frag_idx % 512) * 16, 16)
            fstart, fsize, _ = struct.unpack_from("<QII", fentry, 0)
            raw = self.data[fstart:fstart + (fsize & 0xFFFFFF)]
            fblk = raw if (fsize & (1 << 24)) else lzma.decompress(raw)
            out.extend(fblk[frag_off:frag_off + (file_size - len(out))])
        return bytes(out[:file_size])


def _pack_ie(ie_id: int, value: bytes) -> bytes:
    pad_len = align4(len(value)) - len(value)
    return struct.pack("<II", ie_id, len(value)) + value + (b"\x00" * pad_len)


def encode_ath11k_board2(board_names: list[str], bdf_data: bytes) -> bytes:
    """Encode a single BDF payload under one or more ath11k board names."""
    magic_padded = ATH11K_BOARD_MAGIC + b"\x00"
    magic_padded += b"\x00" * (align4(len(magic_padded)) - len(magic_padded))
    if len(magic_padded) != 20:
        raise AssertionError(f"Expected 20-byte padded magic, got {len(magic_padded)}")

    sub_ies = bytearray()
    for name in board_names:
        name_bytes = name.encode("ascii")
        if b"\x00" in name_bytes:
            raise ValueError(f"Board name must not contain NUL byte: {name!r}")
        sub_ies.extend(_pack_ie(ATH11K_BD_IE_BOARD_NAME, name_bytes))
    sub_ies.extend(_pack_ie(ATH11K_BD_IE_BOARD_DATA, bdf_data))

    return magic_padded + _pack_ie(ATH11K_BD_IE_BOARD, bytes(sub_ies))


def verify_ath11k_board2(blob: bytes, expected_names: list[str], expected_sha256: str) -> None:
    """Parse board-2.bin using the exact logic from Linux ath11k_core_fetch_board_data_api_n()."""
    magic_len = len(ATH11K_BOARD_MAGIC) + 1
    if len(blob) < align4(magic_len) or blob[:magic_len] != ATH11K_BOARD_MAGIC + b"\x00":
        raise AssertionError("Invalid QCA-ATH11K-BOARD magic")

    pos = align4(magic_len)
    parsed_names: list[str] = []
    parsed_datas: list[bytes] = []

    while len(blob) - pos > 8:
        ie_id, ie_len = struct.unpack_from("<II", blob, pos)
        pos += 8
        if len(blob) - pos < align4(ie_len):
            raise AssertionError(f"Truncated outer IE id={ie_id} len={ie_len}")
        if ie_id == ATH11K_BD_IE_BOARD:
            inner = blob[pos:pos + ie_len]
            ipos = 0
            while len(inner) - ipos > 8:
                sid, slen = struct.unpack_from("<II", inner, ipos)
                ipos += 8
                if len(inner) - ipos < align4(slen):
                    raise AssertionError(f"Truncated inner IE sid={sid} slen={slen}")
                sdata = inner[ipos:ipos + slen]
                if sid == ATH11K_BD_IE_BOARD_NAME:
                    parsed_names.append(sdata.decode("ascii"))
                elif sid == ATH11K_BD_IE_BOARD_DATA:
                    parsed_datas.append(sdata)
                else:
                    raise AssertionError(f"Unexpected inner IE id={sid}")
                ipos += align4(slen)
            if ipos != len(inner):
                raise AssertionError(f"Unparsed trailing bytes in outer IE: {len(inner) - ipos}")
        else:
            raise AssertionError(f"Unexpected outer IE id={ie_id}")
        pos += align4(ie_len)

    if pos != len(blob):
        raise AssertionError(f"Unparsed trailing bytes in board-2.bin: {len(blob) - pos}")
    if parsed_names != expected_names:
        raise AssertionError(f"Board names mismatch: got {parsed_names}, expected {expected_names}")
    if len(parsed_datas) != 1:
        raise AssertionError(f"Expected 1 board data payload, got {len(parsed_datas)}")
    got_sha = sha256_bytes(parsed_datas[0])
    if got_sha != expected_sha256:
        raise AssertionError(f"Embedded BDF SHA256 mismatch: {got_sha} != {expected_sha256}")


def download_nwrt_image(dest: str) -> None:
    print(f"Downloading pinned NWrt image from {NWRT_REPO}@{NWRT_COMMIT}...")
    req = urllib.request.Request(NWRT_URL, headers={"User-Agent": "OpenWrt-RAX3000Q-CI"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    with open(dest, "wb") as f:
        f.write(data)


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract and pack ath11k board-2.bin for CMCC RAX3000Q/QY")
    parser.add_argument("--out-dir", required=True, help="Output directory (e.g. openwrt/package/firmware/ipq-wifi/files)")
    parser.add_argument("--nwrt-image", help="Optional local path to pinned NWrt factory image")
    parser.add_argument("--b24", help="Optional local path to pre-extracted bdwlan.b24")
    parser.add_argument("--b60", help="Optional local path to pre-extracted bdwlan.b60")
    parser.add_argument("--cache-image", default="/tmp/nwrt-rax3000qy-qsdk122-ap.bin", help="Download destination when --nwrt-image is omitted")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    raw_bdfs: dict[str, bytes] = {}

    if args.b24 and args.b60:
        raw_bdfs["ipq5018"] = open(args.b24, "rb").read()
        raw_bdfs["qcn6122"] = open(args.b60, "rb").read()
    elif args.b24 or args.b60:
        parser.error("Specify both --b24 and --b60 together, or neither.")
    else:
        img_path = args.nwrt_image or args.cache_image
        if not os.path.isfile(img_path):
            download_nwrt_image(img_path)
        img_data = open(img_path, "rb").read()
        img_sha = sha256_bytes(img_data)
        if img_sha != NWRT_SHA256:
            print(f"ERROR: NWrt image SHA256 mismatch: got {img_sha}, expected {NWRT_SHA256}", file=sys.stderr)
            return 1
        print(f"Verified NWrt image SHA256: {img_sha}")

        sqfs_data = extract_ubi_volume(img_data, "rootfs")
        reader = SquashFSReader(sqfs_data)
        for key, spec in EXPECTED_BDFS.items():
            raw_bdfs[key] = reader.read_path(spec["sqfs_path"])

    for key, spec in EXPECTED_BDFS.items():
        bdf = raw_bdfs[key]
        if len(bdf) != spec["size"]:
            print(f"ERROR: {key} BDF size mismatch: got {len(bdf)}, expected {spec['size']}", file=sys.stderr)
            return 1
        bdf_sha = sha256_bytes(bdf)
        if bdf_sha != spec["sha256"]:
            print(f"ERROR: {key} BDF SHA256 mismatch: got {bdf_sha}, expected {spec['sha256']}", file=sys.stderr)
            return 1
        board2 = encode_ath11k_board2(spec["board_names"], bdf)
        verify_ath11k_board2(board2, spec["board_names"], spec["sha256"])

        out_path = os.path.join(args.out_dir, spec["out_name"])
        with open(out_path, "wb") as f:
            f.write(board2)
        print(
            f"OK: {out_path} ({len(board2)} bytes, sha256={sha256_bytes(board2)})\n"
            f"    BDF sha256={bdf_sha}\n"
            f"    names={spec['board_names']}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
