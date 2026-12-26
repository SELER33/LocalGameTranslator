# -*- coding: utf-8 -*-
"""纯 Python 原生 Unity 二进制提取器单元测试（100% 合成二进制夹具）。"""
from __future__ import annotations

import json
import os
import shutil
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import importlib.util

# 兼容以包形式导入 30_src（与运行时及 build_exe 一致）
import types

if "gt_core" not in sys.modules:
    _pkg = types.ModuleType("gt_core")
    _pkg.__path__ = [os.path.join(ROOT, "30_src")]
    sys.modules["gt_core"] = _pkg

from gt_core import extractor, unity_extractor


def _align4_bytes(b: bytes) -> bytes:
    rem = len(b) % 4
    return b if rem == 0 else b + b"\x00" * (4 - rem)


def _unity_str_bytes(s: str) -> bytes:
    raw = s.encode("utf-8")
    return _align4_bytes(struct.pack("<I", len(raw)) + raw)


def _build_lz4_literals_only(data: bytes) -> bytes:
    """构造标准 LZ4 raw block（纯字面量编码），用于构造真实 UnityFS 压缩块。"""
    n = len(data)
    if n < 15:
        return bytes([n << 4]) + data
    out = bytearray([0xF0])
    rem = n - 15
    while rem >= 255:
        out.append(255)
        rem -= 255
    out.append(rem)
    out.extend(data)
    return bytes(out)


def _build_serialized_file_v22(objects: list[tuple[int, bytes]]) -> bytes:
    """构造最小合法的 Unity 6 SerializedFile v22（小端，无 TypeTree）。
    objects: [(class_id, obj_payload_bytes), ...]
    """
    unique_cids = list(dict.fromkeys(cid for cid, _ in objects))
    cid_to_tid = {cid: idx for idx, cid in enumerate(unique_cids)}

    meta = bytearray()
    meta.extend(b"6000.0.50f1\x00")
    meta.extend(struct.pack("<I", 19))  # target_platform = StandaloneWindows64
    meta.append(0)  # enable_type_tree = False

    # Types table
    meta.extend(struct.pack("<I", len(unique_cids)))
    for cid in unique_cids:
        meta.extend(struct.pack("<i", cid))
        meta.append(0)  # is_stripped_type
        meta.extend(struct.pack("<h", 0 if cid == 114 else -1))  # script_type_index
        if cid == 114:
            meta.extend(b"\x11" * 16)  # script_id hash
        meta.extend(b"\x22" * 16)  # old_type_hash

    # Objects table
    meta.extend(struct.pack("<I", len(objects)))
    data_buf = bytearray()
    for idx, (cid, payload) in enumerate(objects):
        # 4-byte align object entry
        while len(meta) % 4 != 0:
            meta.append(0)
        obj_off = len(data_buf)
        data_buf.extend(_align4_bytes(payload))
        meta.extend(struct.pack("<q", idx + 1))  # path_id
        meta.extend(struct.pack("<qIi", obj_off, len(payload), cid_to_tid[cid]))

    # ScriptTypes / Externals / RefTypes / UserInfo (all 0)
    meta.extend(struct.pack("<III", 0, 0, 0))
    meta.append(0)

    # Header: 16B legacy + 4B endian/reserved + 28B v22 header = 48B
    header_size = 48
    meta_size = len(meta)
    data_off = (header_size + meta_size + 15) & ~15
    pad_before_data = data_off - (header_size + meta_size)
    file_size = data_off + len(data_buf)

    hdr = bytearray()
    hdr.extend(struct.pack(">IIII", 0, 0, 22, 0))
    hdr.extend(bytes([0, 0, 0, 0]))  # endian=0 (little), 3 reserved
    hdr.extend(struct.pack(">IQQQ", meta_size, file_size, data_off, 0))
    return bytes(hdr) + bytes(meta) + (b"\x00" * pad_before_data) + bytes(data_buf)


def _build_unityfs_v8(nodes: list[tuple[str, bytes]]) -> bytes:
    """构造最小合法的 Unity 6 UnityFS v8 归档（LZ4HC blocksInfo + LZ4 数据块 + 16B 对齐）。"""
    concat = bytearray()
    node_entries = []
    for npath, nbytes in nodes:
        off = len(concat)
        concat.extend(nbytes)
        node_entries.append((off, len(nbytes), 4, npath))

    raw_data = bytes(concat)
    comp_data = _build_lz4_literals_only(raw_data)

    # BlocksInfo: 16B hash + block_count + block(u_sz, c_sz, flags) + node_count + nodes
    info = bytearray(b"\x00" * 16)
    info.extend(struct.pack(">I", 1))
    info.extend(struct.pack(">IIH", len(raw_data), len(comp_data), 0x0043))  # LZ4HC
    info.extend(struct.pack(">I", len(node_entries)))
    for off, sz, nflags, npath in node_entries:
        info.extend(struct.pack(">QQI", off, sz, nflags))
        info.extend(npath.encode("utf-8") + b"\x00")

    comp_info = _build_lz4_literals_only(bytes(info))

    hdr_prefix = b"UnityFS\x00" + struct.pack(">I", 8) + b"5.x.x\x00" + b"6000.0.50f1\x00"
    # Header total before alignment = len(hdr_prefix) + 20
    pre_info_len = len(hdr_prefix) + 20
    info_pad = ((pre_info_len + 15) & ~15) - pre_info_len
    after_info = pre_info_len + info_pad + len(comp_info)
    data_pad = ((after_info + 15) & ~15) - after_info
    total_size = after_info + data_pad + len(comp_data)

    flags = 0x243  # LZ4HC + blocksInfo at start + 16B block align
    hdr = hdr_prefix + struct.pack(">QIII", total_size, len(comp_info), len(info), flags)
    return hdr + (b"\x00" * info_pad) + comp_info + (b"\x00" * data_pad) + comp_data


def _build_il2cpp_metadata(strings: list[str]) -> bytes:
    """构造最小合法的 IL2CPP global-metadata.dat (v31, magic=0xFAB11BAF)。"""
    str_blob = bytearray()
    lit_blob = bytearray()
    for s in strings:
        raw = s.encode("utf-8")
        idx = len(str_blob)
        str_blob.extend(raw)
        lit_blob.extend(struct.pack("<II", len(raw), idx))
    lit_off = 64
    data_off = lit_off + len(lit_blob)
    hdr = bytearray(64)
    struct.pack_into("<IIIIII", hdr, 0, 0xFAB11BAF, 31, lit_off, len(lit_blob), data_off, len(str_blob))
    return bytes(hdr) + bytes(lit_blob) + bytes(str_blob)


class TestUnityNativeExtractor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ut_unity_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_lz4_decompress_block_literal_and_rle_overlap(self):
        # 构造含字面量 "ABC" + 重叠偏移 1 重复 8 次（"C"*8）的 LZ4 raw block
        # token: lit_len=3 (0x30), match_len=8 => low nibble = 8-4 = 4 => token = 0x34
        lz4_stream = bytes([0x34]) + b"ABC" + struct.pack("<H", 1)
        out = unity_extractor.lz4_decompress_block(lz4_stream, 11)
        self.assertEqual(out, b"ABCCCCCCCCC")

    def test_unityfs_v8_and_serialized_v22_extraction(self):
        # 构造 TextAsset(JSON) + TextAsset(CSV) + MonoBehaviour(TMP_Text) + 被跳过的 Font SDF MonoBehaviour
        ta_json = _unity_str_bytes("chapter1_dialogue.json") + _unity_str_bytes(
            json.dumps({
                "prefab_path": "Assets/Prefabs/Hero.prefab",
                "guid": "d3b07384d113edec49eaa6238ad5ff00",
                "speaker": "Elena",
                "line": "Welcome back to the harbor, traveler!",
            })
        )
        ta_csv = _unity_str_bytes("strings.csv") + _unity_str_bytes(
            "key,en,note\nBTN_START,New Adventure,MainMenuPrefab\nQUEST_01,Find the ancient compass in the ruins.,\n"
        )
        # MonoBehaviour: 28B header + name + aligned TMP strings
        mb_dialogue = (
            b"\x00" * 28
            + _unity_str_bytes("DialogueNode_01")
            + _unity_str_bytes("The storm is rolling in from the northern bay.")
            + _unity_str_bytes("<Gamepad>/leftStick")
            + _unity_str_bytes("ffeb00ff")
            + _unity_str_bytes("HeroController, Assembly-CSharp")
            + _unity_str_bytes("Highlighted")
            + _unity_str_bytes("@camControl x:0 y:0 size:5")
        )
        mb_font = (
            b"\x00" * 28
            + _unity_str_bytes("NotoSans_SDF")
            + _unity_str_bytes("This string inside font SDF asset should be skipped completely.")
        )

        sf_blob = _build_serialized_file_v22([
            (49, ta_json),
            (49, ta_csv),
            (114, mb_dialogue),
            (114, mb_font),
        ])
        bundle_bytes = _build_unityfs_v8([
            ("CAB-synthetic-01", sf_blob),
            ("CAB-synthetic-01.resS", b"\xff" * 4096),
            ("unity default resources", sf_blob),
        ])

        game_dir = os.path.join(self.tmp, "DemoUnityGame")
        data_dir = os.path.join(game_dir, "DemoUnityGame_Data")
        aa_dir = os.path.join(data_dir, "StreamingAssets", "aa", "StandaloneWindows64")
        os.makedirs(aa_dir, exist_ok=True)
        with open(os.path.join(game_dir, "UnityPlayer.dll"), "wb") as f:
            f.write(b"MZ")
        with open(os.path.join(aa_dir, "dialogue.bundle"), "wb") as f:
            f.write(bundle_bytes)

        # 同时放入会污染旧版提取器的 Unity 系统配置 JSON，验证严格过滤为 0 垃圾
        with open(os.path.join(data_dir, "StreamingAssets", "aa", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({
                "m_CatalogLocations": [{
                    "m_InternalId": "{UnityEngine.AddressableAssets.Addressables.RuntimePath}/catalog.bin",
                    "m_ProviderId": "UnityEngine.ResourceManagement.ResourceProviders.ContentCatalogProvider",
                    "m_ResourceType": {
                        "m_AssemblyName": "Unity.Addressables, Version=0.0.0.0, Culture=neutral, PublicKeyToken=null",
                        "m_ClassName": "UnityEngine.AddressableAssets.ResourceLocators.ContentCatalogData",
                    },
                }]
            }, f)
        with open(
            os.path.join(data_dir, "StreamingAssets", "UnityServicesProjectConfiguration.json"),
            "w",
            encoding="utf-8",
        ) as f:
            json.dump({"Keys": ["com.unity.services.core.environment-name"], "Values": [{"m_Value": "production"}]}, f)

        out_json = os.path.join(self.tmp, "out.json")
        res = extractor.extract_from_game_dir(game_dir, out_json_path=out_json)
        self.assertEqual(res.engine, "unity")
        with open(out_json, "r", encoding="utf-8") as f:
            extracted = json.load(f)

        # 验证真实文本全被抽出
        self.assertIn("Welcome back to the harbor, traveler!", extracted)
        self.assertIn("New Adventure", extracted)
        self.assertIn("Find the ancient compass in the ruins.", extracted)
        self.assertIn("The storm is rolling in from the northern bay.", extracted)

        # 验证系统噪音与字体 SDF 资产全部被过滤
        for junk in (
            "Assets/Prefabs/Hero.prefab",
            "d3b07384d113edec49eaa6238ad5ff00",
            "<Gamepad>/leftStick",
            "ffeb00ff",
            "HeroController, Assembly-CSharp",
            "Highlighted",
            "@camControl x:0 y:0 size:5",
            "This string inside font SDF asset should be skipped completely.",
            "production",
            "com.unity.services.core.environment-name",
            "Unity.Addressables, Version=0.0.0.0, Culture=neutral, PublicKeyToken=null",
        ):
            self.assertNotIn(junk, extracted)

    def test_il2cpp_metadata_fallback_and_noise_filter(self):
        game_dir = os.path.join(self.tmp, "SmallIl2cppGame")
        meta_dir = os.path.join(game_dir, "SmallIl2cppGame_Data", "il2cpp_data", "Metadata")
        os.makedirs(meta_dir, exist_ok=True)
        with open(os.path.join(game_dir, "UnityPlayer.dll"), "wb") as f:
            f.write(b"MZ")

        meta_bytes = _build_il2cpp_metadata([
            "Hold on, we need to cross the bridge before sunset.",
            "Failed to load bundle from disk.",
            "GUILayout state invalid. Verify calls match.",
            "en-US",
            "\u3040\u30a0",
            "❌ Deserialize 'value', type='",
            "The lighthouse keeper left a secret note on the desk.",
        ])
        with open(os.path.join(meta_dir, "global-metadata.dat"), "wb") as f:
            f.write(meta_bytes)

        items, scanned, warnings = extractor.extract_unity(game_dir)
        self.assertGreaterEqual(scanned, 1)
        self.assertEqual(warnings, [])
        self.assertIn("Hold on, we need to cross the bridge before sunset.", items)
        self.assertIn("The lighthouse keeper left a secret note on the desk.", items)
        self.assertNotIn("Failed to load bundle from disk.", items)
        self.assertNotIn("GUILayout state invalid. Verify calls match.", items)
        self.assertNotIn("en-US", items)
        self.assertNotIn("\u3040\u30a0", items)
        self.assertNotIn("❌ Deserialize 'value', type='", items)

    def test_dotnet_pe_us_heap_extraction(self):
        # 构造最小合法的 PE32 + CLI Header + BSJB 元数据 + #US UTF-16LE 字符串堆
        us_stream = bytearray(b"\x00")
        for s in (
            "The ancient gate opens slowly.",
            "Failed to open save file.",
            "Please select a save slot to continue.",
        ):
            u16 = s.encode("utf-16-le") + b"\x00"
            us_stream.append(len(u16))  # < 128 bytes single-byte compressed int
            us_stream.extend(u16)

        # BSJB metadata header at file offset 0x200 (RVA 0x2000)
        bsjb = bytearray(b"BSJB")
        bsjb.extend(struct.pack("<HHI", 1, 1, 0))
        ver_str = b"v4.0.30319\x00\x00"
        bsjb.extend(struct.pack("<I", len(ver_str)))
        bsjb.extend(ver_str)
        bsjb.extend(struct.pack("<HH", 0, 1))  # flags=0, n_streams=1
        stream_hdr_pos = len(bsjb)
        # Placeholder offset + size + "#US\0"
        bsjb.extend(struct.pack("<II", 0, len(us_stream)) + b"#US\x00")
        us_rel_off = len(bsjb)
        struct.pack_into("<I", bsjb, stream_hdr_pos, us_rel_off)
        bsjb.extend(us_stream)

        # CLI header (72 bytes) at file offset 0x200 (RVA 0x1800 -> meta RVA 0x2000)
        cli_hdr = bytearray(72)
        struct.pack_into("<IHHII", cli_hdr, 0, 72, 2, 5, 0x2000, len(bsjb))

        # PE file layout: DOS header (0x80) + PE sig & COFF (24) + PE32 opt (224) + 1 section (40) -> ends at 0x1A0
        pe = bytearray(0xA00 + len(bsjb))
        pe[0:2] = b"MZ"
        pe_off = 0x80
        struct.pack_into("<I", pe, 0x3C, pe_off)
        pe[pe_off : pe_off + 4] = b"PE\x00\x00"
        struct.pack_into("<H", pe, pe_off + 6, 1)  # NumberOfSections = 1
        opt_sz = 224
        struct.pack_into("<H", pe, pe_off + 20, opt_sz)
        opt_off = pe_off + 24
        struct.pack_into("<H", pe, opt_off, 0x10B)  # PE32
        # DataDirectory[14] (CLI header) at opt_off + 96 + 14*8
        struct.pack_into("<II", pe, opt_off + 96 + 14 * 8, 0x1800, 72)

        # Single section mapping RVA 0x1800..0x3800 -> RawPtr 0x200
        sec_off = opt_off + opt_sz
        pe[sec_off : sec_off + 8] = b".text\x00\x00\x00"
        struct.pack_into("<IIII", pe, sec_off + 8, 0x2000, 0x1800, 0x2000, 0x200)

        pe[0x200 : 0x200 + len(cli_hdr)] = cli_hdr
        # RVA 0x2000 maps to RawPtr 0x200 + (0x2000 - 0x1800) = 0xA00
        pe[0xA00 : 0xA00 + len(bsjb)] = bsjb

        dll_path = os.path.join(self.tmp, "Assembly-CSharp.dll")
        with open(dll_path, "wb") as f:
            f.write(pe)

        found = []
        cnt = unity_extractor.extract_dotnet_us_strings(dll_path, found.append)
        self.assertEqual(cnt, 2)
        self.assertIn("The ancient gate opens slowly.", found)
        self.assertIn("Please select a save slot to continue.", found)
        self.assertNotIn("Failed to open save file.", found)

    def test_dotnet_rich_text_and_ui_labels_preserved(self):
        # 校验代码堆富文本字符串与普通首字母大写冒号标签不再被误过滤，同时仍拦截日志/空标签
        self.assertTrue(
            unity_extractor.is_unity_translatable_text(
                "<color=yellow>Role</color>: Explorer (starts with map)", strict_code_strings=True
            )
        )
        self.assertTrue(
            unity_extractor.is_unity_translatable_text(
                "<color=yellow>Recommended for beginners</color>", strict_code_strings=True
            )
        )
        self.assertTrue(unity_extractor.is_unity_translatable_text("Bonus: +500g", strict_code_strings=True))
        self.assertTrue(unity_extractor.is_unity_translatable_text("Growth:", strict_code_strings=True))
        self.assertFalse(unity_extractor.is_unity_translatable_text("</color>", strict_code_strings=True))
        self.assertFalse(unity_extractor.is_unity_translatable_text("<color=yellow>", strict_code_strings=True))
        self.assertFalse(unity_extractor.is_unity_translatable_text("AudioManager: clip missing", strict_code_strings=True))
        self.assertFalse(unity_extractor.is_unity_translatable_text("save_path: /tmp/a", strict_code_strings=True))
        self.assertFalse(unity_extractor.is_unity_translatable_text("Failed to load asset", strict_code_strings=True))

        # 构造多行富文本 #US 条目，验证整块与拆行都会被抽出
        multi = "<color=yellow>Role</color>: Explorer\nStarts with an ancient map.\n<color=yellow>Recommended for beginners</color>"
        us_stream = bytearray(b"\x00")
        u16 = multi.encode("utf-16-le") + b"\x00"
        us_stream.append(0x80 | (len(u16) >> 8))
        us_stream.append(len(u16) & 0xFF)
        us_stream.extend(u16)
        bsjb = bytearray(b"BSJB")
        bsjb.extend(struct.pack("<HHI", 1, 1, 0))
        ver_str = b"v4.0.30319\x00\x00"
        bsjb.extend(struct.pack("<I", len(ver_str)) + ver_str + struct.pack("<HH", 0, 1))
        shp = len(bsjb)
        bsjb.extend(struct.pack("<II", 0, len(us_stream)) + b"#US\x00")
        struct.pack_into("<I", bsjb, shp, len(bsjb))
        bsjb.extend(us_stream)
        cli_hdr = bytearray(72)
        struct.pack_into("<IHHII", cli_hdr, 0, 72, 2, 5, 0x2000, len(bsjb))
        pe = bytearray(0xA00 + len(bsjb))
        pe[0:2] = b"MZ"
        struct.pack_into("<I", pe, 0x3C, 0x80)
        pe[0x80:0x84] = b"PE\x00\x00"
        struct.pack_into("<H", pe, 0x86, 1)
        struct.pack_into("<H", pe, 0x94, 224)
        struct.pack_into("<H", pe, 0x98, 0x10B)
        struct.pack_into("<II", pe, 0x98 + 96 + 14 * 8, 0x1800, 72)
        pe[0x98 + 224 : 0x98 + 232] = b".text\x00\x00\x00"
        struct.pack_into("<IIII", pe, 0x98 + 232, 0x2000, 0x1800, 0x2000, 0x200)
        pe[0x200 : 0x200 + len(cli_hdr)] = cli_hdr
        pe[0xA00 : 0xA00 + len(bsjb)] = bsjb
        dll_path = os.path.join(self.tmp, "RichText.dll")
        with open(dll_path, "wb") as f:
            f.write(pe)
        found = []
        unity_extractor.extract_dotnet_us_strings(dll_path, found.append)
        self.assertIn(multi, found)
        self.assertIn("Starts with an ancient map.", found)
        self.assertIn("<color=yellow>Recommended for beginners</color>", found)

    def test_slash_ui_buttons_base_label_and_dotnet_enum_extraction(self):
        # 1. 双词斜杠 UI 按钮 & 带冒号数值的富文本短标签放行，普通路径仍拦截
        self.assertTrue(unity_extractor.is_unity_translatable_text("Confirm/Start", strict_code_strings=False))
        self.assertTrue(unity_extractor.is_unity_translatable_text("Combat/Arena", strict_code_strings=False))
        self.assertTrue(unity_extractor.is_unity_translatable_text("Base: <color=yellow>100%</color>", strict_code_strings=False))
        self.assertTrue(unity_extractor.is_unity_translatable_text("Death (<color=yellow>x1.3</color>)", strict_code_strings=False))
        self.assertTrue(unity_extractor.is_unity_translatable_text("IronMan (<color=yellow>x1.3</color>)", strict_code_strings=False))
        # Hyphen-wrapped section headers, numbered UI buttons, lowercase parenthetical unit buttons & PascalCase stat colon labels
        for lbl in ("-Other-", "-Quests-", "-SexSkills-", "-Bodyfeatures-", "-Interests-", "Starter 1", "Starter 2", "sleep(<color=yellow>6h</color>)", "nap(3h)"):
            self.assertTrue(unity_extractor.is_unity_translatable_text(lbl, strict_code_strings=False), lbl)
        for cs_lbl in ("LustDamage:", "LustResistance:", "MaxLV:", "sleep(6h)", "nap(3h)"):
            self.assertTrue(unity_extractor.is_unity_translatable_text(cs_lbl, strict_code_strings=True), cs_lbl)
        self.assertFalse(unity_extractor.is_unity_translatable_text("Assets/UI/Panel.png", strict_code_strings=False))
        self.assertFalse(unity_extractor.is_unity_translatable_text("ui/button", strict_code_strings=False))

        # 2. 构造最小合法 PE32 + #~ (TypeRef/TypeDef/Field) + #Strings 堆，验证 Enum 成员精确提取
        strings = bytearray(b"\x00")
        str_idx = {}

        def _add_str(s: str) -> int:
            if s not in str_idx:
                str_idx[s] = len(strings)
                strings.extend(s.encode("utf-8") + b"\x00")
            return str_idx[s]

        # Pre-populate names
        for nm in (
            "System", "Enum", "Profession", "RenderMode", "GameMod",
            "value__", "None", "Merchant", "Architect", "UniqueStarter", "ElementalLock", "Additive",
        ):
            _add_str(nm)

        # #~ table stream header (24 bytes): valid_mask bits 1(TypeRef), 2(TypeDef), 4(Field)
        valid_mask = (1 << 1) | (1 << 2) | (1 << 4)
        tbl = bytearray(24)
        struct.pack_into("<Q", tbl, 8, valid_mask)
        # Row counts: TypeRef=1, TypeDef=2, Field=7
        tbl.extend(struct.pack("<III", 1, 2, 7))
        # TypeRef[0]: ResolutionScope(2)=0, Name="Enum", Namespace="System"
        tbl.extend(struct.pack("<HHH", 0, _add_str("Enum"), _add_str("System")))
        # System.Enum TypeRef coded index = (1 << 2) | 1 = 5
        enum_ext = (1 << 2) | 1
        # TypeDef[0]: Profession (fields 1..5 -> value__, None, Merchant, Architect, UniqueStarter, ElementalLock -> 6 fields)
        tbl.extend(struct.pack("<IHHHHH", 0, _add_str("Profession"), 0, enum_ext, 1, 1))
        # TypeDef[1]: RenderMode (skipped technical enum; field 7 -> Additive)
        tbl.extend(struct.pack("<IHHHHH", 0, _add_str("RenderMode"), 0, enum_ext, 7, 1))
        # Fields (flags=0x0050 Static|Literal for real members, 0x0006 for value__)
        for fflags, fnm in (
            (0x0006, "value__"),
            (0x0050, "None"),
            (0x0050, "Merchant"),
            (0x0050, "Architect"),
            (0x0050, "UniqueStarter"),
            (0x0050, "ElementalLock"),
            (0x0050, "Additive"),
        ):
            tbl.extend(struct.pack("<HHH", fflags, _add_str(fnm), 0))

        # Assemble BSJB with #~ and #Strings streams
        ver_str = b"v4.0.30319\x00\x00"
        bsjb = bytearray(b"BSJB")
        bsjb.extend(struct.pack("<HHI", 1, 1, 0) + struct.pack("<I", len(ver_str)) + ver_str + struct.pack("<HH", 0, 2))
        hdr_tbl_pos = len(bsjb)
        bsjb.extend(struct.pack("<II", 0, len(tbl)) + b"#~\x00\x00")
        hdr_str_pos = len(bsjb)
        bsjb.extend(struct.pack("<II", 0, len(strings)) + b"#Strings\x00\x00\x00\x00")
        struct.pack_into("<I", bsjb, hdr_tbl_pos, len(bsjb))
        bsjb.extend(tbl)
        struct.pack_into("<I", bsjb, hdr_str_pos, len(bsjb))
        bsjb.extend(strings)

        cli_hdr = bytearray(72)
        struct.pack_into("<IHHII", cli_hdr, 0, 72, 2, 5, 0x2000, len(bsjb))
        pe = bytearray(0xA00 + len(bsjb))
        pe[0:2] = b"MZ"
        struct.pack_into("<I", pe, 0x3C, 0x80)
        pe[0x80:0x84] = b"PE\x00\x00"
        struct.pack_into("<H", pe, 0x86, 1)
        struct.pack_into("<H", pe, 0x94, 224)
        struct.pack_into("<H", pe, 0x98, 0x10B)
        struct.pack_into("<II", pe, 0x98 + 96 + 14 * 8, 0x1800, 72)
        pe[0x98 + 224 : 0x98 + 232] = b".text\x00\x00\x00"
        struct.pack_into("<IIII", pe, 0x98 + 232, 0x2000, 0x1800, 0x2000, 0x200)
        pe[0x200 : 0x200 + len(cli_hdr)] = cli_hdr
        pe[0xA00 : 0xA00 + len(bsjb)] = bsjb

        dll_path = os.path.join(self.tmp, "Enums.dll")
        with open(dll_path, "wb") as f:
            f.write(pe)

        found = []
        cnt = unity_extractor.extract_dotnet_enum_names(dll_path, found.append)
        self.assertEqual(cnt, 4)
        self.assertEqual(set(found), {"Merchant", "Architect", "UniqueStarter", "ElementalLock"})
        self.assertNotIn("None", found)
        self.assertNotIn("Additive", found)

    def test_monobehaviour_string_array_multiline_block_extraction(self):
        # 构造 MonoBehaviour：包含 1 个合法的多行日记 string[]（含空行 ""）+ 1 个混杂 UUID 的非文本数组
        diary_lines = [
            "-冒険者の記録 第3項-",
            "",
            "北の遺跡には古い扉が眠っている。",
            "鍵は塔の最上階に隠されている。",
        ]
        diary_arr = struct.pack("<I", len(diary_lines)) + b"".join(_unity_str_bytes(s) for s in diary_lines)
        uuid_arr = (
            struct.pack("<I", 2)
            + _unity_str_bytes("設定項目")
            + _unity_str_bytes("3c0e1fc7-752c-4176-b795-ea2acc2d8dbc")
        )
        mb_notes = b"\x00" * 28 + _unity_str_bytes("NoteBoard_01") + diary_arr + uuid_arr
        sf_blob = _build_serialized_file_v22([(114, mb_notes)])

        found = []
        unity_extractor.extract_from_serialized_bytes(sf_blob, found.append)

        expected_joined = "\n".join(diary_lines)
        self.assertIn(expected_joined, found)
        self.assertIn("-冒険者の記録 第3項-", found)
        self.assertIn("北の遺跡には古い扉が眠っている。", found)
        # 混杂 UUID 的数组不应拼出多行块，也不应提取 UUID 本身
        self.assertNotIn("設定項目\n3c0e1fc7-752c-4176-b795-ea2acc2d8dbc", found)
        self.assertNotIn("3c0e1fc7-752c-4176-b795-ea2acc2d8dbc", found)

    def test_pascal_case_game_terms_and_tech_blacklist(self):
        for term in (
            "HealthPotion",
            "StrongHealthPotion",
            "ManaAmulet",
            "LeatherArmor",
            "DancerOutfit",
            "DrainPowder",
            "SparkPowder",
            "LeatherGloves",
            "WaterPotion",
            "PoisonTongue",
        ):
            self.assertTrue(
                unity_extractor.is_unity_translatable_text(term, strict_code_strings=False),
                f"Expected MonoBehaviour game term accepted: {term}",
            )
            self.assertFalse(
                unity_extractor.is_unity_translatable_text(term, strict_code_strings=True),
                f"Expected strict code-heap rejection: {term}",
            )
        for tech in (
            "MainMenuCanvas",
            "AudioManager",
            "ButtonController",
            "PlayerTransform",
            "ScrollView",
            "ShaderGraph",
            "CameraController",
        ):
            self.assertFalse(
                unity_extractor.is_unity_translatable_text(tech, strict_code_strings=False),
                f"Expected tech identifier rejected: {tech}",
            )

    def test_emit_code_string_rich_text_short_labels(self):
        emitted = []
        unity_extractor._emit_code_string("<color=#FFAA00><b>Craft</b> item (", emitted.append)
        self.assertIn("Craft item", emitted)
        self.assertIn("Craft", emitted)
        self.assertIn("item", emitted)

        emitted2 = []
        unity_extractor._emit_code_string("<color=#55FF55><b>Upgrade</b> hero (", emitted2.append)
        self.assertIn("Upgrade hero", emitted2)
        self.assertIn("Upgrade", emitted2)
        self.assertIn("hero", emitted2)

        emitted3 = []
        unity_extractor._emit_code_string("\nRank: <b>", emitted3.append)
        self.assertIn("Rank:", emitted3)


if __name__ == "__main__":
    unittest.main()
