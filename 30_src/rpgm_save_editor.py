# -*- coding: utf-8 -*-
"""纯 Python RPG Maker MV (.rpgsave) / MZ (.rmmzsave) 离线存档修改器（M4，零第三方依赖）。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import zlib
from typing import Any, Callable, Dict, List, Optional, Tuple

_KEY_STR_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
_BASE_REV_DICT: Dict[str, Dict[str, int]] = {}


def _get_base_value(alphabet: str, character: str) -> int:
    table = _BASE_REV_DICT.get(alphabet)
    if table is None:
        table = {ch: idx for idx, ch in enumerate(alphabet)}
        _BASE_REV_DICT[alphabet] = table
    if character not in table:
        raise ValueError(f"非法 LZString Base64 字符: {character!r}")
    return table[character]


def _lz_compress(uncompressed: str, bits_per_char: int, get_char_from_int: Callable[[int], str]) -> str:
    if uncompressed is None:
        return ""
    context_dictionary: Dict[str, int] = {}
    context_dictionary_to_create: Dict[str, bool] = {}
    context_w = ""
    context_enlarge_in = 2
    context_dict_size = 3
    context_num_bits = 2
    context_data: List[str] = []
    context_data_val = 0
    context_data_position = 0

    def _write_bit(bit: int) -> None:
        nonlocal context_data_val, context_data_position
        context_data_val = (context_data_val << 1) | bit
        if context_data_position == bits_per_char - 1:
            context_data_position = 0
            context_data.append(get_char_from_int(context_data_val))
            context_data_val = 0
        else:
            context_data_position += 1

    def _write_bits(num_bits: int, value: int) -> None:
        v = value
        for _ in range(num_bits):
            _write_bit(v & 1)
            v >>= 1

    def _emit_w() -> None:
        nonlocal context_w, context_enlarge_in, context_dict_size, context_num_bits
        if context_w in context_dictionary_to_create:
            code0 = ord(context_w[0])
            if code0 < 256:
                _write_bits(context_num_bits, 0)
                _write_bits(8, code0)
            else:
                _write_bits(context_num_bits, 1)
                _write_bits(16, code0)
            context_enlarge_in -= 1
            if context_enlarge_in == 0:
                context_enlarge_in = 1 << context_num_bits
                context_num_bits += 1
            del context_dictionary_to_create[context_w]
        else:
            _write_bits(context_num_bits, context_dictionary[context_w])
        context_enlarge_in -= 1
        if context_enlarge_in == 0:
            context_enlarge_in = 1 << context_num_bits
            context_num_bits += 1

    for ch in uncompressed:
        if ch not in context_dictionary:
            context_dictionary[ch] = context_dict_size
            context_dict_size += 1
            context_dictionary_to_create[ch] = True
        context_wc = context_w + ch
        if context_wc in context_dictionary:
            context_w = context_wc
        else:
            _emit_w()
            context_dictionary[context_wc] = context_dict_size
            context_dict_size += 1
            context_w = ch

    if context_w != "":
        _emit_w()

    _write_bits(context_num_bits, 2)

    while True:
        context_data_val <<= 1
        if context_data_position == bits_per_char - 1:
            context_data.append(get_char_from_int(context_data_val))
            break
        context_data_position += 1
    return "".join(context_data)


def _lz_decompress(length: int, reset_value: int, get_next_value: Callable[[int], int]) -> str:
    if length == 0:
        return ""
    dictionary: List[str] = ["", "", ""]
    enlarge_in = 4
    dict_size = 4
    num_bits = 3
    result: List[str] = []
    data_val = get_next_value(0)
    data_position = reset_value
    data_index = 1

    def _read_bits(count: int) -> int:
        nonlocal data_val, data_position, data_index
        bits = 0
        maxpower = 1 << count
        power = 1
        while power != maxpower:
            resb = data_val & data_position
            data_position >>= 1
            if data_position == 0:
                data_position = reset_value
                data_val = get_next_value(data_index) if data_index < length else 0
                data_index += 1
            bits |= (1 if resb > 0 else 0) * power
            power <<= 1
        return bits

    nxt = _read_bits(2)
    if nxt == 0:
        c = chr(_read_bits(8))
    elif nxt == 1:
        c = chr(_read_bits(16))
    elif nxt == 2:
        return ""
    else:
        raise ValueError("LZString 数据头损坏。")

    dictionary.append(c)
    w = c
    result.append(c)

    while True:
        if data_index > length + 1:
            return ""
        c_code = _read_bits(num_bits)
        if c_code == 0:
            dictionary.append(chr(_read_bits(8)))
            c_code = dict_size
            dict_size += 1
            enlarge_in -= 1
        elif c_code == 1:
            dictionary.append(chr(_read_bits(16)))
            c_code = dict_size
            dict_size += 1
            enlarge_in -= 1
        elif c_code == 2:
            return "".join(result)

        if enlarge_in == 0:
            enlarge_in = 1 << num_bits
            num_bits += 1

        if c_code < len(dictionary):
            entry = dictionary[c_code]
        elif c_code == dict_size:
            entry = w + w[0]
        else:
            raise ValueError(f"LZString 解码索引越界: {c_code}")
        result.append(entry)
        dictionary.append(w + entry[0])
        dict_size += 1
        enlarge_in -= 1
        w = entry
        if enlarge_in == 0:
            enlarge_in = 1 << num_bits
            num_bits += 1


def lzstring_compress_to_base64(text: str) -> str:
    if text == "":
        return ""
    res = _lz_compress(text, 6, lambda a: _KEY_STR_B64[a])
    rem = len(res) % 4
    if rem:
        res += "=" * (4 - rem)
    return res


def lzstring_decompress_from_base64(encoded: str) -> str:
    s = (encoded or "").strip()
    if not s:
        return ""
    return _lz_decompress(len(s), 32, lambda i: _get_base_value(_KEY_STR_B64, s[i]))


def _unwrap_array(node: Any) -> Optional[List[Any]]:
    if isinstance(node, list):
        return node
    if isinstance(node, dict) and isinstance(node.get("@a"), list):
        return node["@a"]
    return None


def _try_parse_json_dict(text: str) -> Dict[str, Any]:
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("存档顶层不是 JSON 对象。")
    return obj


_MAX_SAVE_FILE_BYTES = 64 * 1024 * 1024
_MAX_SAVE_ZLIB_BYTES = 32 * 1024 * 1024


def _safe_zlib_decompress(data: bytes, max_bytes: int = _MAX_SAVE_ZLIB_BYTES, wbits: int = zlib.MAX_WBITS) -> bytes:
    dec = zlib.decompressobj(wbits)
    out = dec.decompress(data, max_bytes + 1)
    if len(out) > max_bytes or dec.unconsumed_tail:
        raise ValueError("压缩数据超过安全大小上限")
    tail = dec.flush()
    if len(out) + len(tail) > max_bytes:
        raise ValueError("压缩数据超过安全大小上限")
    return out + tail


def load_rpgm_save(save_path: str) -> Tuple[str, Dict[str, Any]]:
    if not save_path or not os.path.isfile(save_path):
        raise FileNotFoundError(f"存档文件不存在: {save_path}")
    if os.path.getsize(save_path) > _MAX_SAVE_FILE_BYTES:
        raise ValueError("存档文件超过安全大小上限。")
    with open(save_path, "rb") as f:
        raw = f.read(_MAX_SAVE_FILE_BYTES + 1)
    if len(raw) > _MAX_SAVE_FILE_BYTES:
        raise ValueError("存档文件超过安全大小上限。")
    if not raw:
        raise ValueError("存档文件为空。")

    low = save_path.lower()
    stripped = raw.lstrip()
    if stripped.startswith(b"{"):
        return "json", _try_parse_json_dict(raw.decode("utf-8-sig"))

    if low.endswith(".rmmzsave") or raw[:1] == b"\x78":
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                dec = _safe_zlib_decompress(raw, max_bytes=_MAX_SAVE_ZLIB_BYTES, wbits=wbits).decode("utf-8")
                return "rmmz", _try_parse_json_dict(dec)
            except Exception:
                continue

    try:
        b64_text = raw.decode("utf-8-sig").strip()
        dec = lzstring_decompress_from_base64(b64_text)
        if dec:
            return "rpgm_mv", _try_parse_json_dict(dec)
    except Exception:
        pass

    for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
        try:
            dec = _safe_zlib_decompress(raw, max_bytes=_MAX_SAVE_ZLIB_BYTES, wbits=wbits).decode("utf-8")
            return "rmmz", _try_parse_json_dict(dec)
        except Exception:
            continue

    raise ValueError("无法识别或解析该存档（仅支持标准 RPG Maker MV .rpgsave / MZ .rmmzsave / 明文 JSON）。")


def save_rpgm_save(save_path: str, fmt: str, data: Dict[str, Any]) -> Tuple[str, str]:
    if not isinstance(data, dict):
        raise ValueError("存档数据必须是 dict。")
    abs_path = os.path.abspath(save_path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"存档文件不存在: {abs_path}")

    json_text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    if fmt == "rmmz":
        payload = zlib.compress(json_text.encode("utf-8"), level=6)
    elif fmt == "rpgm_mv":
        payload = lzstring_compress_to_base64(json_text).encode("utf-8")
    elif fmt == "json":
        payload = json_text.encode("utf-8")
    else:
        raise ValueError(f"未知存档格式: {fmt}")

    orig_bak = abs_path + ".orig.bak"
    last_bak = abs_path + ".last.bak"
    if not os.path.isfile(orig_bak):
        shutil.copy2(abs_path, orig_bak)
    shutil.copy2(abs_path, last_bak)

    parent = os.path.dirname(abs_path) or "."
    fd, tmp_path = tempfile.mkstemp(prefix="lgt_save_", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "wb") as wf:
            wf.write(payload)
        os.replace(tmp_path, abs_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return orig_bak, last_bak


def restore_rpgm_save_backup(save_path: str) -> str:
    abs_path = os.path.abspath(save_path)
    for cand in (abs_path + ".orig.bak", abs_path + ".last.bak"):
        if os.path.isfile(cand):
            shutil.copy2(cand, abs_path)
            return cand
    raise FileNotFoundError("未找到可用的存档备份（.orig.bak / .last.bak）。")


def discover_save_files(game_dir: str) -> List[str]:
    root = os.path.abspath(game_dir)
    found: List[str] = []
    for sub in ("save", "saves", os.path.join("www", "save")):
        d = os.path.join(root, sub)
        if not os.path.isdir(d):
            continue
        try:
            for fn in sorted(os.listdir(d)):
                low = fn.lower()
                if not low.endswith((".rpgsave", ".rmmzsave", ".json")):
                    continue
                if low.startswith(("config.", "global.")):
                    continue
                found.append(os.path.join(d, fn))
        except OSError:
            continue
    return found


def _save_slot_key(save_path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(save_path)))


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _snapshot_matches_save(rec: Dict[str, Any], save_path: str) -> bool:
    slot_key = rec.get("slot_key")
    if slot_key:
        return slot_key == _save_slot_key(save_path)
    source = rec.get("source_path")
    return bool(source) and _save_slot_key(source) == _save_slot_key(save_path)


def _save_backup_bucket(save_path: str, backup_root: Optional[str] = None) -> str:
    if backup_root is None:
        from .config import WORK_DIR
        backup_root = os.path.join(WORK_DIR, "save_backups")
    norm_parent = os.path.normcase(os.path.realpath(os.path.dirname(os.path.abspath(save_path))))
    stem = re.sub(r"[^\w\-]+", "_", os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(save_path)))) or "game").strip("_") or "game"
    bucket_id = f"{stem[:24]}_{hashlib.sha256(norm_parent.encode('utf-8')).hexdigest()[:10]}"
    bucket = os.path.realpath(os.path.join(backup_root, bucket_id))
    root_real = os.path.realpath(backup_root)
    if os.path.commonpath([root_real, bucket]) != root_real:
        raise ValueError("快照目录超出安全边界")
    os.makedirs(bucket, exist_ok=True)
    return bucket


def _load_snapshot_index(bucket: str) -> List[Dict[str, Any]]:
    idx_path = os.path.join(bucket, "index.json")
    if not os.path.isfile(idx_path):
        return []
    try:
        with open(idx_path, "r", encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, list) else []
    except Exception:
        return []


def _save_snapshot_index(bucket: str, items: List[Dict[str, Any]]) -> None:
    idx_path = os.path.join(bucket, "index.json")
    tmp = idx_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp, idx_path)


def create_save_snapshot(
    save_path: str,
    note: str = "",
    backup_root: Optional[str] = None,
) -> Dict[str, Any]:
    if not save_path or not os.path.isfile(save_path):
        raise FileNotFoundError(f"存档文件不存在: {save_path}")
    bucket = _save_backup_bucket(save_path, backup_root=backup_root)
    abs_save = os.path.abspath(save_path)
    items = _load_snapshot_index(bucket)
    existing_ids = {str(it.get("id", "")) for it in items}
    now_ns = time.time_ns()
    ts = time.strftime("%Y%m%d_%H%M%S", time.localtime(now_ns // 1_000_000_000))
    base_id = f"{ts}_{now_ns % 1_000_000_000:09d}"
    snap_id = base_id
    base_name = re.sub(r"[^\w.\-]+", "_", os.path.basename(abs_save))
    seq = 0
    while snap_id in existing_ids or os.path.exists(os.path.join(bucket, f"{snap_id}_{base_name}")):
        seq += 1
        snap_id = f"{base_id}_{seq}"
    snap_fn = f"{snap_id}_{base_name}"
    snap_abs = os.path.realpath(os.path.join(bucket, snap_fn))
    if os.path.commonpath([bucket, snap_abs]) != bucket:
        raise ValueError("快照文件名非法")
    shutil.copy2(abs_save, snap_abs)
    rec = {
        "id": snap_id,
        "filename": snap_fn,
        "source_path": abs_save,
        "slot_name": os.path.basename(abs_save),
        "slot_key": _save_slot_key(abs_save),
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "size": os.path.getsize(snap_abs),
        "note": (note or "").strip(),
        "sha256": _sha256_file(snap_abs),
    }
    items.append(rec)
    _save_snapshot_index(bucket, items)
    return rec


def list_save_snapshots(
    save_path: str,
    backup_root: Optional[str] = None,
) -> List[Dict[str, Any]]:
    if not save_path:
        return []
    bucket = _save_backup_bucket(save_path, backup_root=backup_root)
    items = _load_snapshot_index(bucket)
    items.sort(key=lambda r: str(r.get("id", "")), reverse=True)
    return [
        it for it in items
        if _snapshot_matches_save(it, save_path)
        and os.path.isfile(os.path.join(bucket, str(it.get("filename", ""))))
    ]


def restore_save_snapshot(
    save_path: str,
    snapshot_id: str,
    backup_root: Optional[str] = None,
) -> str:
    if not save_path or not os.path.isfile(save_path):
        raise FileNotFoundError(f"存档文件不存在: {save_path}")
    bucket = _save_backup_bucket(save_path, backup_root=backup_root)
    items = _load_snapshot_index(bucket)
    rec = next((it for it in items if it.get("id") == snapshot_id), None)
    if not rec:
        raise FileNotFoundError(f"未找到指定快照: {snapshot_id}")
    if not _snapshot_matches_save(rec, save_path):
        slot = rec.get("slot_name") or os.path.basename(str(rec.get("source_path") or ""))
        raise ValueError(f"快照不属于当前存档槽位，已拒绝还原（快照槽位：{slot}）")
    expected = str(rec.get("sha256") or "").strip().lower()
    if len(expected) not in (16, 64) or not re.fullmatch(r"[0-9a-f]+", expected):
        raise ValueError("快照缺少有效的 SHA-256 校验值，已拒绝还原")
    snap_abs = os.path.realpath(os.path.join(bucket, str(rec.get("filename", ""))))
    if os.path.commonpath([bucket, snap_abs]) != bucket or not os.path.isfile(snap_abs):
        raise FileNotFoundError("快照文件已丢失或路径非法")
    actual = _sha256_file(snap_abs)
    if actual[:len(expected)] != expected:
        raise ValueError("快照文件 SHA-256 校验失败，文件可能已损坏或被篡改，已拒绝还原")
    shutil.copy2(save_path, save_path + ".last.bak")
    tmp = save_path + ".restore.tmp"
    shutil.copy2(snap_abs, tmp)
    os.replace(tmp, save_path)
    return snap_abs


def delete_save_snapshot(
    save_path: str,
    snapshot_id: str,
    backup_root: Optional[str] = None,
) -> bool:
    if not save_path:
        return False
    bucket = _save_backup_bucket(save_path, backup_root=backup_root)
    items = _load_snapshot_index(bucket)
    kept: List[Dict[str, Any]] = []
    removed = False
    for it in items:
        if it.get("id") == snapshot_id and _snapshot_matches_save(it, save_path):
            snap_abs = os.path.realpath(os.path.join(bucket, str(it.get("filename", ""))))
            if os.path.commonpath([bucket, snap_abs]) == bucket and os.path.isfile(snap_abs):
                try:
                    os.remove(snap_abs)
                except OSError:
                    pass
            removed = True
        else:
            kept.append(it)
    if removed:
        _save_snapshot_index(bucket, kept)
    return removed


def load_rpgm_name_tables(save_path: str) -> Dict[str, Any]:
    save_dir = os.path.dirname(os.path.abspath(save_path))
    web_root = os.path.dirname(save_dir)
    data_dir = os.path.join(web_root, "data")
    if not os.path.isdir(data_dir):
        data_dir = os.path.join(os.path.dirname(web_root), "www", "data")

    zh_map: Dict[str, str] = {}
    for zp in (os.path.join(web_root, "zh_patch.json"), os.path.join(os.path.dirname(web_root), "zh_patch.json")):
        if os.path.isfile(zp):
            try:
                with open(zp, "r", encoding="utf-8-sig") as f:
                    obj = json.load(f)
                if isinstance(obj, dict):
                    zh_map = {str(k): str(v) for k, v in obj.items() if isinstance(v, str) and v}
                break
            except Exception:
                pass

    def _tr(s: str) -> str:
        return zh_map.get(s, s) if s else ""

    tables: Dict[str, Any] = {
        "switches": {},
        "variables": {},
        "actors": {},
        "items": {},
        "weapons": {},
        "armors": {},
    }
    if not os.path.isdir(data_dir):
        return tables

    sys_path = os.path.join(data_dir, "System.json")
    if os.path.isfile(sys_path):
        try:
            with open(sys_path, "r", encoding="utf-8-sig") as f:
                sys_obj = json.load(f)
            for idx, nm in enumerate(sys_obj.get("switches") or []):
                if idx > 0 and nm:
                    tables["switches"][idx] = _tr(str(nm))
            for idx, nm in enumerate(sys_obj.get("variables") or []):
                if idx > 0 and nm:
                    tables["variables"][idx] = _tr(str(nm))
        except Exception:
            pass

    for key, fn in (("actors", "Actors.json"), ("items", "Items.json"), ("weapons", "Weapons.json"), ("armors", "Armors.json")):
        fp = os.path.join(data_dir, fn)
        if not os.path.isfile(fp):
            continue
        try:
            with open(fp, "r", encoding="utf-8-sig") as f:
                arr = json.load(f)
            if isinstance(arr, list):
                for row in arr:
                    if isinstance(row, dict) and isinstance(row.get("id"), int) and row.get("name"):
                        tables[key][row["id"]] = _tr(str(row["name"]))
        except Exception:
            pass
    return tables


def extract_save_summary(data: Dict[str, Any]) -> Dict[str, Any]:
    party = data.get("party") if isinstance(data.get("party"), dict) else {}
    gold = int(party.get("_gold") or 0)

    actors_out: List[Dict[str, Any]] = []
    actors_node = data.get("actors") if isinstance(data.get("actors"), dict) else {}
    actors_arr = _unwrap_array(actors_node.get("_data")) or []
    for idx, ac in enumerate(actors_arr):
        if not isinstance(ac, dict):
            continue
        aid = int(ac.get("_actorId") or idx)
        pplus = _unwrap_array(ac.get("_paramPlus")) or [0] * 8
        while len(pplus) < 8:
            pplus.append(0)
        exp_val = ac.get("_exp")
        actors_out.append({
            "id": aid,
            "name": str(ac.get("_name") or ""),
            "level": int(ac.get("_level") or 1),
            "hp": int(ac.get("_hp") or 0),
            "mp": int(ac.get("_mp") or 0),
            "exp_map": dict(exp_val) if isinstance(exp_val, dict) else {},
            "class_id": int(ac.get("_classId") or 1),
            "param_plus": [int(x or 0) for x in pplus[:8]],
        })

    def _read_bag(field: str) -> Dict[int, int]:
        raw_bag = party.get(field)
        out: Dict[int, int] = {}
        if isinstance(raw_bag, dict):
            for k, v in raw_bag.items():
                if str(k).isdigit():
                    out[int(k)] = int(v or 0)
        return out

    sw_node = data.get("switches") if isinstance(data.get("switches"), dict) else {}
    sw_arr = _unwrap_array(sw_node.get("_data")) or []
    switches = {i: bool(sw_arr[i]) for i in range(1, len(sw_arr)) if sw_arr[i] is not None}

    var_node = data.get("variables") if isinstance(data.get("variables"), dict) else {}
    var_arr = _unwrap_array(var_node.get("_data")) or []
    variables = {i: var_arr[i] for i in range(1, len(var_arr)) if var_arr[i] is not None}

    return {
        "gold": gold,
        "actors": actors_out,
        "items": _read_bag("_items"),
        "weapons": _read_bag("_weapons"),
        "armors": _read_bag("_armors"),
        "switches": switches,
        "variables": variables,
    }


def _ensure_dict(parent: Dict[str, Any], key: str) -> Dict[str, Any]:
    val = parent.get(key)
    if not isinstance(val, dict):
        val = {}
        parent[key] = val
    return val


def _ensure_list_slot(parent: Dict[str, Any], key: str, index: int) -> List[Any]:
    node = parent.get(key)
    if isinstance(node, list):
        arr = node
    elif isinstance(node, dict) and isinstance(node.get("@a"), list):
        arr = node["@a"]
    else:
        arr = []
        parent[key] = arr
    while len(arr) <= index:
        arr.append(None)
    return arr


def set_save_gold(data: Dict[str, Any], gold: int) -> None:
    party = _ensure_dict(data, "party")
    party["_gold"] = max(0, int(gold))


def set_save_actor_stats(
    data: Dict[str, Any],
    actor_id: int,
    level: Optional[int] = None,
    hp: Optional[int] = None,
    mp: Optional[int] = None,
    exp: Optional[int] = None,
    param_plus: Optional[List[int]] = None,
) -> None:
    actors_node = _ensure_dict(data, "actors")
    arr = _unwrap_array(actors_node.get("_data")) or []
    target: Optional[Dict[str, Any]] = None
    for idx, ac in enumerate(arr):
        if isinstance(ac, dict) and int(ac.get("_actorId") or idx) == int(actor_id):
            target = ac
            break
    if target is None:
        raise ValueError(f"存档中未找到角色 ID={actor_id}")
    if level is not None:
        target["_level"] = max(1, int(level))
    if hp is not None:
        target["_hp"] = max(0, int(hp))
    if mp is not None:
        target["_mp"] = max(0, int(mp))
    if exp is not None:
        cid = str(target.get("_classId") or 1)
        exp_map = _ensure_dict(target, "_exp")
        exp_map[cid] = max(0, int(exp))
    if param_plus is not None:
        pp = [int(x) for x in param_plus[:8]]
        while len(pp) < 8:
            pp.append(0)
        cur = target.get("_paramPlus")
        if isinstance(cur, dict) and isinstance(cur.get("@a"), list):
            cur["@a"] = pp
        else:
            target["_paramPlus"] = pp


def set_save_item_count(data: Dict[str, Any], category: str, item_id: int, count: int) -> None:
    key_map = {"items": "_items", "weapons": "_weapons", "armors": "_armors"}
    if category not in key_map:
        raise ValueError(f"不支持的物品类别: {category}")
    party = _ensure_dict(data, "party")
    bag = _ensure_dict(party, key_map[category])
    n = max(0, int(count))
    sk = str(int(item_id))
    if n == 0:
        bag.pop(sk, None)
    else:
        bag[sk] = n


def set_save_switch(data: Dict[str, Any], switch_id: int, value: bool) -> None:
    sid = max(1, int(switch_id))
    sw_node = _ensure_dict(data, "switches")
    arr = _ensure_list_slot(sw_node, "_data", sid)
    arr[sid] = bool(value)


def set_save_variable(data: Dict[str, Any], var_id: int, value: Any) -> None:
    vid = max(1, int(var_id))
    var_node = _ensure_dict(data, "variables")
    arr = _ensure_list_slot(var_node, "_data", vid)
    arr[vid] = value
