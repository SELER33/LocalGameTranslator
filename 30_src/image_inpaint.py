# -*- coding: utf-8 -*-
"""无痕图像修复（LaMa ONNX）与 Pillow 系统默认字体嵌字渲染模块。

特性：
- LaMa ONNX（OpenCV 官方 Apache-2.0，88.3 MB）按需通过 33Turbo 下载至 10_model/inpaint/ 并执行 SHA-256 校验。
- 采用「局部带上下文裁剪 → 512x512 推理 → 羽化掩码混合」管线，仅修改文字掩码区域，非文字像素 100% 无损保留。
- 保留原图 EXIF 方向与 RGBA 透明通道。
- 内置边缘环状采样填充（edge）与半透明字幕底条（banner）两种零模型回退模式。
- 渲染阶段使用 Pillow 调用 Windows 系统默认中文字体（微软雅黑 msyh.ttc），自动二分拟合字号、对比色与描边，支持横排与日漫竖排。
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .config import MODEL_DIR
from .image_ocr import OcrTextBlock, _download_single_verified_file, ocr_file_urls

INPAINT_MODEL_DIR = os.path.join(MODEL_DIR, "inpaint")

LAMA_MODEL_SPEC: Dict[str, object] = {
    "key": "LaMa-2025Jan",
    "label": "LaMa 无痕修图模型 (88.3 MB · OpenCV 官方 Apache-2.0)",
    "repo": "opencv/inpainting_lama",
    "license": "Apache-2.0",
    "filename": "inpainting_lama_2025jan.onnx",
    "size_bytes": 92591623,
    "sha256": "7df918ac3921d3daf0aae1d219776cf0dc4e4935f035af81841b40adcf74fdf2",
}

INPAINT_MODES: Tuple[Tuple[str, str], ...] = (
    ("lama", "无痕修图 (LaMa)"),
    ("edge", "边缘擦除 (轻量)"),
    ("banner", "半透明字幕底条"),
)

_MIN_INPAINT_BYTES = 30 * 1024 * 1024
_VERTICAL_PUNCT_MAP = str.maketrans({
    "「": "﹁",
    "」": "﹂",
    "『": "﹃",
    "』": "﹄",
    "（": "︵",
    "）": "︶",
    "(": "︵",
    ")": "︶",
    "【": "︻",
    "】": "︼",
    "[": "﹇",
    "]": "﹈",
    "—": "︱",
    "―": "︱",
    "…": "︙",
    "～": "︴",
    "~": "︴",
    "ー": "丨",
})
_CJK_NO_BREAK_PUNCT = set("，。、！？；：）》」』】…—,.!?;:)]}")
_SESSION_LOCK = threading.Lock()
_SESSION_CACHE: Dict[str, "LamaOnnxInpainter"] = {}


@dataclass
class RenderedOcrImage:
    output_path: str
    used_mode: str
    font_name: str
    block_count: int
    elapsed_s: float


def get_inpaint_model_path(inpaint_dir: Optional[str] = None) -> str:
    base = os.path.abspath(inpaint_dir or INPAINT_MODEL_DIR)
    return os.path.join(base, str(LAMA_MODEL_SPEC["filename"]))


def is_inpaint_model_ready(inpaint_dir: Optional[str] = None) -> Tuple[bool, str]:
    path = get_inpaint_model_path(inpaint_dir)
    if os.path.isfile(path):
        try:
            sz = os.path.getsize(path)
            if sz >= _MIN_INPAINT_BYTES:
                return True, f"LaMa 无痕修图模型已就绪（{sz / 1048576:.1f} MB）"
        except OSError:
            pass
    return False, "未就绪（需额外下载 LaMa 88.3 MB，或改用轻量边缘擦除/底条）"


def download_inpaint_model(
    inpaint_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    base = os.path.abspath(inpaint_dir or INPAINT_MODEL_DIR)
    os.makedirs(base, exist_ok=True)
    need_mb = 256
    try:
        free_mb = shutil.disk_usage(base).free // (1024 * 1024)
        if free_mb < need_mb:
            raise RuntimeError(f"磁盘空间不足：可用 {free_mb:,} MB，至少需要 {need_mb:,} MB")
    except OSError:
        pass
    dest = get_inpaint_model_path(base)
    urls = ocr_file_urls(str(LAMA_MODEL_SPEC["repo"]), str(LAMA_MODEL_SPEC["filename"]))
    _download_single_verified_file(
        urls,
        dest,
        str(LAMA_MODEL_SPEC["sha256"]),
        "LaMa 无痕修图模型",
        log_cb=log_cb,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
    )
    if log_cb:
        log_cb(f"[修图模型] LaMa 已就绪（{dest}）")
    return dest


def _clamp_box(box: Tuple[int, int, int, int], w: int, h: int) -> Tuple[int, int, int, int]:
    x1, y1, x2, y2 = box
    x1 = max(0, min(w, int(x1)))
    y1 = max(0, min(h, int(y1)))
    x2 = max(x1, min(w, int(x2)))
    y2 = max(y1, min(h, int(y2)))
    return x1, y1, x2, y2


def _block_mask_pad(block: OcrTextBlock) -> int:
    if block.lines:
        hs = [max(1, (ln.bbox[2] - ln.bbox[0]) if ln.vertical else (ln.bbox[3] - ln.bbox[1])) for ln in block.lines]
        est = sum(hs) / len(hs)
    else:
        est = max(1, (block.bbox[2] - block.bbox[0]) if block.vertical else (block.bbox[3] - block.bbox[1]))
    return max(4, min(14, int(round(est * 0.18))))


def _build_mask_for_blocks(size: Tuple[int, int], blocks: Sequence[OcrTextBlock]) -> Image.Image:
    w, h = size
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    for blk in blocks:
        pad = _block_mask_pad(blk)
        polys = blk.polygons or []
        drew = False
        for poly in polys:
            if len(poly) >= 3:
                xs = [p[0] for p in poly]
                ys = [p[1] for p in poly]
                cx = sum(xs) / len(xs)
                cy = sum(ys) / len(ys)
                expanded = []
                for px, py in poly:
                    dx = px - cx
                    dy = py - cy
                    dist = max(1.0, (dx * dx + dy * dy) ** 0.5)
                    expanded.append((
                        max(0, min(w, int(round(px + dx / dist * pad)))),
                        max(0, min(h, int(round(py + dy / dist * pad)))),
                    ))
                draw.polygon(expanded, fill=255)
                drew = True
        if not drew:
            x1, y1, x2, y2 = _clamp_box((blk.bbox[0] - pad, blk.bbox[1] - pad, blk.bbox[2] + pad, blk.bbox[3] + pad), w, h)
            draw.rectangle((x1, y1, x2, y2), fill=255)
    return mask


def _group_patch_windows(blocks: Sequence[OcrTextBlock], img_w: int, img_h: int) -> List[Tuple[int, int, int, int]]:
    if not blocks:
        return []
    wins: List[List[int]] = []
    for blk in blocks:
        x1, y1, x2, y2 = _clamp_box(blk.bbox, img_w, img_h)
        bw = max(1, x2 - x1)
        bh = max(1, y2 - y1)
        ctx_pad = max(64, int(round(max(bw, bh) * 0.65)))
        wx1, wy1, wx2, wy2 = x1 - ctx_pad, y1 - ctx_pad, x2 + ctx_pad, y2 + ctx_pad
        # 尽量向正方形靠拢，减少 512x512 缩放时的纵横比畸变
        side = min(max(img_w, img_h), max(wx2 - wx1, wy2 - wy1))
        cx = (wx1 + wx2) * 0.5
        cy = (wy1 + wy2) * 0.5
        sx1 = int(round(cx - side * 0.5))
        sy1 = int(round(cy - side * 0.5))
        sx2 = sx1 + int(round(side))
        sy2 = sy1 + int(round(side))
        if sx1 < 0:
            sx2 = min(img_w, sx2 - sx1)
            sx1 = 0
        if sx2 > img_w:
            sx1 = max(0, sx1 - (sx2 - img_w))
            sx2 = img_w
        if sy1 < 0:
            sy2 = min(img_h, sy2 - sy1)
            sy1 = 0
        if sy2 > img_h:
            sy1 = max(0, sy1 - (sy2 - img_h))
            sy2 = img_h
        wins.append([sx1, sy1, sx2, sy2])

    merged = True
    while merged:
        merged = False
        next_wins: List[List[int]] = []
        used = [False] * len(wins)
        for i in range(len(wins)):
            if used[i]:
                continue
            a = wins[i][:]
            used[i] = True
            for j in range(i + 1, len(wins)):
                if used[j]:
                    continue
                b = wins[j]
                ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
                ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
                if ix2 > ix1 and iy2 > iy1:
                    inter = (ix2 - ix1) * (iy2 - iy1)
                    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
                    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
                    if inter >= 0.25 * min(area_a, area_b):
                        a = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                        used[j] = True
                        merged = True
            next_wins.append(a)
        wins = next_wins
    return [(w[0], w[1], w[2], w[3]) for w in wins]


class LamaOnnxInpainter:
    """LaMa ONNX 局部裁剪无痕图像修复器（惰性导入 onnxruntime）。"""

    def __init__(self, model_path: str):
        self.model_path = os.path.abspath(model_path)
        import onnxruntime as ort

        avail = set(ort.get_available_providers())
        providers = []
        if "DmlExecutionProvider" in avail:
            providers.append("DmlExecutionProvider")
        providers.append("CPUExecutionProvider")
        try:
            self._session = ort.InferenceSession(self.model_path, providers=providers)
        except Exception:
            self._session = ort.InferenceSession(self.model_path, providers=["CPUExecutionProvider"])

        inputs = self._session.get_inputs()
        self._img_name = "image"
        self._mask_name = "mask"
        self._target_size = 512
        for inp in inputs:
            nm = inp.name.lower()
            if "mask" in nm:
                self._mask_name = inp.name
            elif "img" in nm or "image" in nm:
                self._img_name = inp.name
                shp = inp.shape
                if len(shp) == 4 and isinstance(shp[2], int) and shp[2] > 0:
                    self._target_size = int(shp[2])
        if len(inputs) >= 2 and self._img_name == self._mask_name:
            self._img_name = inputs[0].name
            self._mask_name = inputs[1].name
        self._out_name = self._session.get_outputs()[0].name

    def _run_patch(self, patch_rgb: Image.Image, patch_mask: Image.Image) -> Image.Image:
        pw, ph = patch_rgb.size
        sz = self._target_size
        img_in = patch_rgb.resize((sz, sz), Image.Resampling.BICUBIC)
        msk_in = patch_mask.resize((sz, sz), Image.Resampling.NEAREST)

        img_arr = np.asarray(img_in, dtype=np.float32) / 255.0
        img_nchw = np.transpose(img_arr, (2, 0, 1))[None, ...]
        msk_arr = (np.asarray(msk_in, dtype=np.float32) > 127.0).astype(np.float32)
        msk_nchw = msk_arr[None, None, ...]

        out = self._session.run(
            [self._out_name],
            {self._img_name: img_nchw, self._mask_name: msk_nchw},
        )[0]
        arr = out[0]
        if arr.ndim == 3 and arr.shape[0] == 3:
            arr = np.transpose(arr, (1, 2, 0))
        if float(np.max(arr)) <= 2.0:
            arr = arr * 255.0
        arr_u8 = np.clip(np.round(arr), 0, 255).astype(np.uint8)
        return Image.fromarray(arr_u8, mode="RGB").resize((pw, ph), Image.Resampling.BICUBIC)

    def inpaint(self, img_rgb: Image.Image, blocks: Sequence[OcrTextBlock]) -> Image.Image:
        if not blocks:
            return img_rgb.copy()
        out = img_rgb.copy()
        img_w, img_h = out.size
        full_mask = _build_mask_for_blocks((img_w, img_h), blocks)
        windows = _group_patch_windows(blocks, img_w, img_h)
        for wx1, wy1, wx2, wy2 in windows:
            crop_rgb = out.crop((wx1, wy1, wx2, wy2))
            crop_msk = full_mask.crop((wx1, wy1, wx2, wy2))
            if not crop_msk.getbbox():
                continue
            repaired = self._run_patch(crop_rgb, crop_msk)
            feather = crop_msk.filter(ImageFilter.GaussianBlur(radius=2.0))
            out.paste(repaired, (wx1, wy1), feather)
        return out


def _get_lama_inpainter(model_path: str) -> LamaOnnxInpainter:
    norm = os.path.normcase(os.path.abspath(model_path))
    with _SESSION_LOCK:
        inst = _SESSION_CACHE.get(norm)
        if inst is None:
            inst = LamaOnnxInpainter(model_path)
            _SESSION_CACHE[norm] = inst
        return inst


def inpaint_regions_edge_fill(img_rgb: Image.Image, blocks: Sequence[OcrTextBlock]) -> Image.Image:
    """零模型回退：采样每个文本块外沿 4px 环状像素做平滑中值/渐变填充。"""
    if not blocks:
        return img_rgb.copy()
    arr = np.asarray(img_rgb, dtype=np.uint8).copy()
    h, w, _ = arr.shape
    for blk in blocks:
        pad = max(2, min(8, _block_mask_pad(blk)))
        x1, y1, x2, y2 = _clamp_box((blk.bbox[0] - pad, blk.bbox[1] - pad, blk.bbox[2] + pad, blk.bbox[3] + pad), w, h)
        if x2 - x1 < 2 or y2 - y1 < 2:
            continue
        ring = 4
        ox1, oy1, ox2, oy2 = max(0, x1 - ring), max(0, y1 - ring), min(w, x2 + ring), min(h, y2 + ring)
        samples = []
        if y1 > oy1:
            samples.append(arr[oy1:y1, x1:x2].reshape(-1, 3))
        if oy2 > y2:
            samples.append(arr[y2:oy2, x1:x2].reshape(-1, 3))
        if x1 > ox1:
            samples.append(arr[y1:y2, ox1:x1].reshape(-1, 3))
        if ox2 > x2:
            samples.append(arr[y1:y2, x2:ox2].reshape(-1, 3))
        if samples:
            all_px = np.concatenate(samples, axis=0)
            base_col = np.median(all_px, axis=0)
        else:
            base_col = np.median(arr[y1:y2, x1:x2].reshape(-1, 3), axis=0)

        bh, bw = y2 - y1, x2 - x1
        patch = np.empty((bh, bw, 3), dtype=np.float32)
        if y1 > oy1 and oy2 > y2:
            top_c = np.median(arr[oy1:y1, x1:x2].reshape(-1, 3), axis=0).astype(np.float32)
            bot_c = np.median(arr[y2:oy2, x1:x2].reshape(-1, 3), axis=0).astype(np.float32)
            t = np.linspace(0.0, 1.0, bh, dtype=np.float32)[:, None, None]
            patch[:] = top_c[None, None, :] * (1.0 - t) + bot_c[None, None, :] * t
        else:
            patch[:] = base_col[None, None, :].astype(np.float32)

        patch_img = Image.fromarray(np.clip(np.round(patch), 0, 255).astype(np.uint8), mode="RGB")
        alpha = Image.new("L", (bw, bh), 255)
        if bw > 8 and bh > 8:
            inner = Image.new("L", (bw - 4, bh - 4), 255)
            alpha = Image.new("L", (bw, bh), 0)
            alpha.paste(inner, (2, 2))
            alpha = alpha.filter(ImageFilter.GaussianBlur(radius=1.5))
        orig_patch = Image.fromarray(arr[y1:y2, x1:x2], mode="RGB")
        orig_patch.paste(patch_img, (0, 0), alpha)
        arr[y1:y2, x1:x2] = np.asarray(orig_patch, dtype=np.uint8)
    return Image.fromarray(arr, mode="RGB")


def inpaint_regions_banner(img_rgb: Image.Image, blocks: Sequence[OcrTextBlock]) -> Image.Image:
    """高可读性回退：在文本块位置绘制圆角半透明深色字幕底条。"""
    if not blocks:
        return img_rgb.copy()
    base = img_rgb.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = base.size
    for blk in blocks:
        pad = 4
        x1, y1, x2, y2 = _clamp_box((blk.bbox[0] - pad, blk.bbox[1] - pad, blk.bbox[2] + pad, blk.bbox[3] + pad), w, h)
        r = max(4, min(12, min(x2 - x1, y2 - y1) // 4))
        draw.rounded_rectangle((x1, y1, x2, y2), radius=r, fill=(14, 18, 26, 218))
    return Image.alpha_composite(base, overlay).convert("RGB")


def resolve_system_default_font(bold: bool = False) -> Optional[str]:
    """解析系统默认中文字体路径（Windows 优先微软雅黑 msyh.ttc）。"""
    if sys.platform == "win32":
        windir = os.environ.get("WINDIR") or r"C:\Windows"
        fonts_dir = os.path.join(windir, "Fonts")
        names = (
            ("msyhbd.ttc", "Dengb.ttf", "msyh.ttc", "simhei.ttf", "simsun.ttc", "segoeuib.ttf")
            if bold
            else ("msyh.ttc", "Deng.ttf", "simhei.ttf", "simsun.ttc", "segoeui.ttf")
        )
        for nm in names:
            fp = os.path.join(fonts_dir, nm)
            if os.path.isfile(fp):
                return fp
    elif sys.platform == "darwin":
        for fp in (
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Medium.ttc",
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
        ):
            if os.path.isfile(fp):
                return fp
    else:
        for fp in (
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ):
            if os.path.isfile(fp):
                return fp
    return None


def _load_font(font_path: Optional[str], size: int) -> ImageFont.ImageFont:
    sz = max(8, int(size))
    if font_path:
        try:
            return ImageFont.truetype(font_path, sz)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=sz)
    except TypeError:
        return ImageFont.load_default()


def _rel_luminance(rgb: Sequence[float]) -> float:
    vals = []
    for c in rgb[:3]:
        v = max(0.0, min(1.0, float(c) / 255.0))
        vals.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]


def _contrast_ratio(c1: Sequence[float], c2: Sequence[float]) -> float:
    l1, l2 = _rel_luminance(c1), _rel_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _estimate_block_colors(
    orig_arr: np.ndarray,
    bg_arr: np.ndarray,
    bbox: Tuple[int, int, int, int],
    force_light: bool = False,
) -> Tuple[Tuple[int, int, int], Tuple[int, int, int], bool]:
    if force_light:
        return (248, 250, 255), (12, 16, 24), False
    h, w, _ = bg_arr.shape
    x1, y1, x2, y2 = _clamp_box(bbox, w, h)
    if x2 <= x1 or y2 <= y1:
        return (255, 255, 255), (18, 22, 28), True
    bg_crop = bg_arr[y1:y2, x1:x2].reshape(-1, 3).astype(np.float32)
    orig_crop = orig_arr[y1:y2, x1:x2].reshape(-1, 3).astype(np.float32)
    bg_med = np.median(bg_crop, axis=0)
    bg_std = float(np.mean(np.std(bg_crop, axis=0)))
    diff = np.linalg.norm(orig_crop - bg_crop, axis=1)
    fg_px = orig_crop[diff > 28.0]
    if len(fg_px) >= 12:
        fg_est = np.median(fg_px, axis=0)
    else:
        fg_est = np.array([255.0, 255.0, 255.0] if _rel_luminance(bg_med) < 0.45 else [20.0, 24.0, 32.0])

    if _contrast_ratio(fg_est, bg_med) < 4.5:
        fg_est = np.array([255.0, 255.0, 255.0] if _rel_luminance(bg_med) < 0.45 else [20.0, 24.0, 32.0])

    fg = tuple(int(max(0, min(255, round(v)))) for v in fg_est)
    stroke = (16, 20, 28) if _rel_luminance(fg) > 0.5 else (250, 252, 255)
    need_stroke = bg_std > 18.0
    return fg, stroke, need_stroke  # type: ignore[return-value]


def _wrap_text_to_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: float) -> List[str]:
    lines: List[str] = []
    for para in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not para:
            continue
        cur = ""
        i = 0
        while i < len(para):
            ch = para[i]
            # 尽量保留完整 ASCII 单词不拆断
            if re.match(r"[A-Za-z0-9]", ch):
                j = i + 1
                while j < len(para) and re.match(r"[A-Za-z0-9'’-]", para[j]):
                    j += 1
                tok = para[i:j]
                i = j
            else:
                tok = ch
                i += 1
            cand = cur + tok
            if not cur or draw.textlength(cand, font=font) <= max_w:
                cur = cand
            elif tok in _CJK_NO_BREAK_PUNCT and cur:
                lines.append(cur + tok)
                cur = ""
            elif len(tok) > 1 and draw.textlength(tok, font=font) > max_w:
                if cur.strip():
                    lines.append(cur.rstrip())
                    cur = ""
                for sub_c in tok:
                    if not cur or draw.textlength(cur + sub_c, font=font) <= max_w:
                        cur += sub_c
                    else:
                        lines.append(cur)
                        cur = sub_c
            else:
                lines.append(cur.rstrip())
                cur = tok.lstrip()
        if cur.strip():
            lines.append(cur.rstrip())
    return lines or [text.strip()]


def _fit_and_draw_horizontal(
    draw: ImageDraw.ImageDraw,
    text: str,
    bbox: Tuple[int, int, int, int],
    font_path: Optional[str],
    fg: Tuple[int, int, int],
    stroke_fill: Tuple[int, int, int],
    need_stroke: bool,
) -> None:
    x1, y1, x2, y2 = bbox
    box_w = max(12, x2 - x1)
    box_h = max(12, y2 - y1)
    pad_x = max(2, int(round(min(box_w, box_h) * 0.04)))
    pad_y = max(1, int(round(min(box_w, box_h) * 0.03)))
    avail_w = max(10, box_w - pad_x * 2)
    avail_h = max(10, box_h - pad_y * 2)

    lo = 10
    hi = min(96, max(14, int(round(box_h * 0.92))))
    best_size = lo
    best_lines = _wrap_text_to_width(draw, text, _load_font(font_path, lo), avail_w)
    while lo <= hi:
        mid = (lo + hi) // 2
        font = _load_font(font_path, mid)
        wrapped = _wrap_text_to_width(draw, text, font, avail_w)
        line_h = mid * 1.24
        total_h = line_h * len(wrapped)
        max_lw = max((draw.textlength(ln, font=font) for ln in wrapped), default=0.0)
        if total_h <= avail_h and max_lw <= avail_w + 1.0:
            best_size = mid
            best_lines = wrapped
            lo = mid + 1
        else:
            hi = mid - 1

    font = _load_font(font_path, best_size)
    stroke_w = max(1, int(round(best_size * 0.08))) if need_stroke else 0
    line_h = best_size * 1.24
    total_h = line_h * len(best_lines)
    start_y = y1 + pad_y + max(0.0, (avail_h - total_h) * 0.5)
    center_align = len(best_lines) == 1 or len(text) <= 18
    for idx, ln in enumerate(best_lines):
        lw = draw.textlength(ln, font=font)
        if center_align:
            tx = x1 + pad_x + (avail_w - lw) * 0.5
        else:
            tx = x1 + pad_x
        ty = start_y + idx * line_h
        draw.text(
            (tx, ty),
            ln,
            font=font,
            fill=fg,
            stroke_width=stroke_w,
            stroke_fill=stroke_fill if stroke_w > 0 else None,
        )


def _fit_and_draw_vertical(
    draw: ImageDraw.ImageDraw,
    text: str,
    bbox: Tuple[int, int, int, int],
    font_path: Optional[str],
    fg: Tuple[int, int, int],
    stroke_fill: Tuple[int, int, int],
    need_stroke: bool,
) -> None:
    x1, y1, x2, y2 = bbox
    box_w = max(12, x2 - x1)
    box_h = max(12, y2 - y1)
    chars = list(re.sub(r"\s+", "", text.translate(_VERTICAL_PUNCT_MAP)))
    if not chars:
        return
    pad = 2
    avail_w = max(10, box_w - pad * 2)
    avail_h = max(10, box_h - pad * 2)

    lo = 10
    hi = min(72, max(14, int(round(box_w * 0.9))))
    best_size = lo
    best_cap = max(1, int(avail_h // max(1.0, lo * 1.08)))
    while lo <= hi:
        mid = (lo + hi) // 2
        step_y = mid * 1.08
        step_x = mid * 1.22
        cap = max(1, int(avail_h // step_y))
        cols = (len(chars) + cap - 1) // cap
        if cols * step_x <= avail_w + mid * 0.25:
            best_size = mid
            best_cap = cap
            lo = mid + 1
        else:
            hi = mid - 1

    font = _load_font(font_path, best_size)
    stroke_w = max(1, int(round(best_size * 0.08))) if need_stroke else 0
    step_y = best_size * 1.08
    step_x = best_size * 1.22
    cols = (len(chars) + best_cap - 1) // best_cap
    total_w = cols * step_x
    right_x = x2 - pad - max(0.0, (avail_w - total_w) * 0.5) - step_x
    for idx, ch in enumerate(chars):
        col = idx // best_cap
        row = idx % best_cap
        cx = right_x - col * step_x + (step_x - draw.textlength(ch, font=font)) * 0.5
        cy = y1 + pad + row * step_y
        draw.text(
            (cx, cy),
            ch,
            font=font,
            fill=fg,
            stroke_width=stroke_w,
            stroke_fill=stroke_fill if stroke_w > 0 else None,
        )


def render_translated_image(
    image_path: str,
    blocks: Sequence[OcrTextBlock],
    dest_path: str,
    *,
    inpaint_mode: str = "lama",
    inpaint_model_path: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
) -> RenderedOcrImage:
    """将译文块按原图坐标无痕修图后用系统默认字体回填渲染，保留原图 alpha 透明通道。"""
    t0 = time.perf_counter()
    if not image_path or not os.path.isfile(image_path):
        raise FileNotFoundError(f"找不到原图: {image_path}")

    with Image.open(image_path) as im:
        oriented = ImageOps.exif_transpose(im).copy()

    has_alpha = oriented.mode in ("RGBA", "LA") or (oriented.mode == "P" and "transparency" in oriented.info)
    alpha_ch = oriented.convert("RGBA").getchannel("A") if has_alpha else None
    orig_rgb = oriented.convert("RGB")
    active_blocks = [b for b in blocks if (b.translated or b.text).strip()]

    req_mode = (inpaint_mode or "lama").strip().lower()
    used_mode = req_mode
    if req_mode == "lama":
        m_path = inpaint_model_path or get_inpaint_model_path()
        if os.path.isfile(m_path) and os.path.getsize(m_path) >= _MIN_INPAINT_BYTES:
            if log_cb:
                log_cb(f"[回填渲染] 正在使用 LaMa 无痕修图修复 {len(active_blocks)} 个文字区域...")
            inpainter = _get_lama_inpainter(m_path)
            cleaned_rgb = inpainter.inpaint(orig_rgb, active_blocks)
        else:
            used_mode = "edge"
            if log_cb:
                log_cb("[回填渲染] 未检测到 LaMa 模型，已自动回退为轻量边缘擦除模式。")
            cleaned_rgb = inpaint_regions_edge_fill(orig_rgb, active_blocks)
    elif req_mode == "banner":
        cleaned_rgb = inpaint_regions_banner(orig_rgb, active_blocks)
    else:
        used_mode = "edge"
        cleaned_rgb = inpaint_regions_edge_fill(orig_rgb, active_blocks)

    orig_arr = np.asarray(orig_rgb, dtype=np.uint8)
    bg_arr = np.asarray(cleaned_rgb, dtype=np.uint8)
    font_path = resolve_system_default_font(bold=False)
    font_name = os.path.basename(font_path) if font_path else "Pillow-Default"
    draw = ImageDraw.Draw(cleaned_rgb)

    for blk in active_blocks:
        txt = (blk.translated or blk.text).strip()
        if not txt:
            continue
        fg, stroke, need_stroke = _estimate_block_colors(
            orig_arr,
            bg_arr,
            blk.bbox,
            force_light=(used_mode == "banner"),
        )
        if blk.vertical:
            _fit_and_draw_vertical(draw, txt, blk.bbox, font_path, fg, stroke, need_stroke)
        else:
            _fit_and_draw_horizontal(draw, txt, blk.bbox, font_path, fg, stroke, need_stroke)

    final_img: Image.Image = cleaned_rgb
    if alpha_ch is not None:
        final_img = cleaned_rgb.convert("RGBA")
        final_img.putalpha(alpha_ch)

    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    ext = os.path.splitext(dest_path)[1].lower()
    if ext in (".jpg", ".jpeg"):
        final_img.convert("RGB").save(dest_path, format="JPEG", quality=95)
    elif ext == ".webp":
        final_img.save(dest_path, format="WEBP", quality=92)
    else:
        final_img.save(dest_path, format="PNG")

    dt = time.perf_counter() - t0
    if log_cb:
        log_cb(f"[回填渲染] 完成（模式={used_mode}，字体={font_name}，块数={len(active_blocks)}，耗时={dt:.2f}s）")
    return RenderedOcrImage(
        output_path=os.path.abspath(dest_path),
        used_mode=used_mode,
        font_name=font_name,
        block_count=len(active_blocks),
        elapsed_s=dt,
    )
