# -*- coding: utf-8 -*-
"""全文件第一语言自动识别 + 副语言包滑窗剔除 + 多引擎（RPG Maker / Ren'Py / Unity）代码过滤。"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

import py3langid

# 字符集正则
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
KANA_RE = re.compile(r"[\u3040-\u30ff]")
HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
LATIN_RE = re.compile(r"[A-Za-z]")
ALPHA_ANY_RE = re.compile(r"[A-Za-z\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff]")

SIMP_ZH_HINT_RE = re.compile(r"[这为们说没对请将着过还给让把从并经与应该问题时里头么吗呢吧啊哦呀嘛]")

ES_HARD_RE = re.compile(r"[¿¡ñÑ]")
ES_DIACRITIC_RE = re.compile(r"[áéíóúüÁÉÍÓÚÜ]")
FR_DE_DIACRITIC_RE = re.compile(r"[çÇœŒæÆßäöüÄÖÜàèìòùÀÈÌÒÙâêîôûÂÊÎÔÛ]")

EN_STOP_RE = re.compile(
    r"\b(?:the|and|that|have|for|not|with|you|this|but|his|from|they|she|will|would|"
    r"there|their|what|about|which|when|make|like|time|just|know|take|into|your|good|"
    r"some|could|them|than|then|look|only|come|over|think|also|back|after|work|first|"
    r"well|even|want|because|these|give|most|i'm|you're|don't|can't|won't|it's|that's|"
    r"he's|she's|we're|they're|didn't|doesn't|isn't|aren't|wasn't|weren't|haven't)\b",
    re.I,
)
ES_STOP_RE = re.compile(
    r"\b(?:que|los|las|una|uno|para|por|con|como|pero|más|mas|este|esta|esto|ese|esa|"
    r"eso|todo|toda|todos|todas|también|tambien|muy|sin|sobre|cuando|donde|quien|porque|"
    r"estoy|está|esta|están|estan|estaba|tengo|tiene|tienen|hacer|puede|puedo|puedes|"
    r"quiero|quieres|quiere|algo|nada|aqui|aquí|ahora|antes|después|despues|siempre|"
    r"nunca|creo|sabes|solo|sólo|entonces|bueno|bien|hola|gracias|señor|senor|hasta)\b",
    re.I,
)

# 代码 / 资产 / 标识符过滤正则
CODE_START_RE = re.compile(
    r"^\s*(?:"
    r"(?:let|var|const|function|class|def|import|from|return|elif|except|lambda)\s+[\w$]+"
    r"|(?:uniform|attribute|varying)\s+\w+"
    r"|gl_\w+\s*="
    r"|(?:Movie|Image|Transform|Solid|Frame|AlphaMask|Composite|LiveComposite|ConditionSwitch|DynamicDisplayable|At|Text|Fixed|HBox|VBox|Grid|Button|TextButton|ImageButton)\s*\("
    r"|\$Id:|\$Revision:"
    r")"
)
GLSL_RE = re.compile(
    r"\b(?:gl_[A-Za-z]\w*|vec[234]|mat[234]|sampler2D|projectionMatrix|translationMatrix|u_model_size|u_lod_bias)\b"
)
RENPY_SHADER_RE = re.compile(r"^(?:-?(?:renpy|akumo|shader|mesh)\.[A-Za-z0-9_.\-]+(?:\s+|$))+$")
ASSET_PATH_RE = re.compile(
    r"^(?:[\w.\-\[\],]+/)+[\w.\-\s\[\],]+\.[A-Za-z0-9]{2,5}$"
    r"|^[A-Za-z0-9_\-\[\], ]+\.(?:png|jpg|jpeg|webp|gif|bmp|webm|mp4|ogv|ogg|mp3|wav|flac|rpy|rpyc|rpa|json|ttf|otf|woff2?|glsl|vert|frag|js|css|html|xml|txt|csv|ini|cfg)$",
    re.I,
)
CODE_EXPR_RE = re.compile(
    r"^[A-Za-z_][\w.]*\s*(?:==|!=|>=|<=|\+=|-=|\*=|/=|=)\s*[\w.\"'()\[\]\-+*/\s]+$"
)
IDENT_UNDERSCORE_RE = re.compile(r"^(?:_+[A-Za-z0-9_.\-<>()]+|[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+)$")
SDL_GUID_RE = re.compile(r"^[0-9a-fA-F]{32},")
PY_FRAG_RE = re.compile(
    r"^(?::doc:\b|`[A-Za-z0-9_.\-]+`$|['\"\)\]]*\.[A-Za-z_]\w*\s*\(|[\)\]]*,\s*[a-z_][a-z0-9_]*\s*=)"
    r"|\.<locals>\."
    r"|^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_.]*$"
    r"|^[A-Za-z_][A-Za-z0-9_]*=$"
    r"|^(?:_[A-Za-z][A-Za-z0-9_]*|[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*|[A-Z][A-Za-z0-9]*_[A-Za-z0-9_]+|defaultdict|OrderedDict|namedtuple)\("
    r"|\n\s{4,}`[a-z_][a-z0-9_]*`\n\s{8,}"
)
RPG_ASSET_RE = re.compile(
    r"(?:_[0-9]{4}\b|'pictures'|^pictures'|^[A-Za-z][\w']*(?:\s*-\s*[\w']+){2,}$)"
)
LABEL_RE = re.compile(r"^(?:EV\d+|CG\d+[A-Za-z]?|SC\d+|BG\d+)$", re.I)
ACTION_TAG_RE = re.compile(r"^!!.*!!$", re.S)
DECOR_RE = re.compile(r"^[\-\=_~*#+\s]{3,}$")
URL_RE = re.compile(r"^(?:https?://|ftp://|www\.)\S+$", re.I)
PLACEHOLDER_STRIP_RE = re.compile(
    r"\\[A-Za-z]+(?:\[\d+\])?"
    r"|(?<!%)%\([A-Za-z0-9_]+\)[#0\-+.\d]*[A-Za-z]"
    r"|(?<!%)%\d+\$[sdfr]"
    r"|(?<!%)%(?!%)[#0\-+.\d]*[sdfrx](?![A-Za-z])"
    r"|(?<!\{)\{(?!\{)[^{}\n]{0,96}\}(?!\})"
    r"|(?<!\[)\[(?!\[)[A-Za-z_][A-Za-z0-9_.\[\]'\"!:+\-]{0,80}\](?!\])"
    r"|</?[A-Za-z][^<>\n]{0,60}>"
)
LICENSE_ALLCAPS_RE = re.compile(
    r"\b(?:MERCHANTABILITY|NONINFRINGEMENT|WARRANTIES|LIABILITY|TORT|COPYRIGHT|PERMISSION IS HEREBY GRANTED|WITHOUT WARRANTY OF ANY KIND)\b"
)

_LANGID_IDENTIFIER = py3langid.langid.LanguageIdentifier.from_model_file(
    py3langid.langid.MODEL_FILE, norm_probs=True
)
_LANGID_IDENTIFIER.set_languages(["en", "es", "fr", "de", "pt", "it", "ja", "ko", "ru", "zh"])


def is_code_or_non_text(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    if not ALPHA_ANY_RE.search(t):
        return True
    if t.startswith("MTool_Meta_DO_NOT_REMOVE"):
        return True
    if URL_RE.match(t) or LABEL_RE.match(t) or ACTION_TAG_RE.match(t) or DECOR_RE.search(t):
        return True
    if CODE_START_RE.match(t) or GLSL_RE.search(t) or RENPY_SHADER_RE.match(t):
        return True
    if ASSET_PATH_RE.match(t) or CODE_EXPR_RE.match(t) or IDENT_UNDERSCORE_RE.match(t):
        return True
    if SDL_GUID_RE.match(t) or PY_FRAG_RE.search(t):
        return True
    if RPG_ASSET_RE.search(t):
        return True
    if t.count(";") >= 1 and re.search(r"[={}\[\]()]", t) and not re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", t):
        if re.search(r"\b(?:var|let|const|if|for|while|return|this\.|null|true|false)\b|==|=>|\w+\([^)]*\);", t):
            return True
    if LICENSE_ALLCAPS_RE.search(t):
        return True
    stripped = PLACEHOLDER_STRIP_RE.sub(" ", t).strip()
    if not ALPHA_ANY_RE.search(stripped):
        return True
    if len(stripped) == 1 and LATIN_RE.match(stripped):
        return True
    return False


def classify_raw_lang(text: str) -> Tuple[str, float]:
    t = PLACEHOLDER_STRIP_RE.sub(" ", text).strip()
    if not t:
        return ("other", 0.0)

    has_kana = bool(KANA_RE.search(t))
    has_cjk = bool(CJK_RE.search(t))
    has_hangul = bool(HANGUL_RE.search(t))
    has_cyr = bool(CYRILLIC_RE.search(t))

    if has_kana:
        return ("ja", 0.99)
    if has_hangul:
        return ("ko", 0.99)
    if has_cyr:
        return ("ru", 0.98)
    if has_cjk:
        if SIMP_ZH_HINT_RE.search(t) or len(CJK_RE.findall(t)) >= 6:
            return ("zh", 0.95)
        return ("cjk_ambig", 0.5)

    if ES_HARD_RE.search(t):
        return ("es", 0.99)

    en_hits = len(EN_STOP_RE.findall(t))
    es_hits = len(ES_STOP_RE.findall(t))
    has_es_acc = bool(ES_DIACRITIC_RE.search(t))

    if has_es_acc and es_hits >= 1 and en_hits == 0:
        return ("es", 0.97)
    if en_hits >= 2 and es_hits == 0 and not has_es_acc:
        return ("en", 0.96)
    if es_hits >= 2 and en_hits == 0:
        return ("es", 0.95)

    latin_len = len(LATIN_RE.findall(t))
    if latin_len < 10:
        if has_es_acc:
            return ("es_weak", 0.65)
        if en_hits >= 1 and es_hits == 0:
            return ("en", 0.80)
        if es_hits >= 1 and en_hits == 0:
            return ("es_weak", 0.70)
        return ("latin_short", 0.40)

    lang, prob = _LANGID_IDENTIFIER.classify(t)
    if lang == "es" and en_hits > es_hits and not ES_HARD_RE.search(t):
        return ("en", 0.85)
    if lang in ("zh", "ja", "ko", "ru"):
        return ("latin_short", 0.40)
    return (lang, float(prob))


@dataclass
class ScanResult:
    primary_lang: str
    total: int
    to_translate_indices: List[int] = field(default_factory=list)
    counts: Dict[str, int] = field(default_factory=dict)
    lang_distribution: Dict[str, int] = field(default_factory=dict)


_SHORT_EN_UI_LABEL_RE = re.compile(
    r"^[A-Z][a-z]+(?:\s+(?:[A-Za-z]{2,14}|&)){0,3}$"
)
_EN_TECH_UI_SKIP_RE = re.compile(
    r"\b(?:Raymarcher|Gizmo|PrePass|Singleton|Debug|Shader|Texture|Render|Camera|Collider|Animator|Layer|Axis|Scroll|Wheel|Mesh|Buffer|Probe|Light|Quad|Cube|Submit|Cancel|Change)\b",
    re.I,
)


def _is_short_en_ui_label(text: str) -> bool:
    s = text.strip()
    if len(s) < 3 or len(s) > 28:
        return False
    if any(ch in s for ch in ".,!?;:()[]{}<>\"'=/\\"):
        return False
    if not _SHORT_EN_UI_LABEL_RE.match(s):
        return False
    if _EN_TECH_UI_SKIP_RE.search(s):
        return False
    return True


def scan_entries(
    keys: List[str],
    forced_lang: str = "auto",
    skip_secondary: bool = True,
) -> ScanResult:
    n = len(keys)
    raw_tags: List[str] = ["code"] * n
    raw_conf: List[float] = [0.0] * n
    primary_votes: Counter[str] = Counter()

    for i, k in enumerate(keys):
        if is_code_or_non_text(k):
            raw_tags[i] = "code"
            continue
        lang, conf = classify_raw_lang(k)
        raw_tags[i] = lang
        raw_conf[i] = conf
        if lang in ("en", "ja", "ko", "ru", "es", "fr", "de", "pt", "it") and conf >= 0.80:
            if len(k.strip()) >= 12 or lang in ("ja", "ko", "ru"):
                primary_votes[lang] += 1

    if forced_lang and forced_lang.lower() != "auto":
        primary = forced_lang.lower()
    elif primary_votes:
        primary = primary_votes.most_common(1)[0][0]
    else:
        primary = "en"

    strong_lang: List[str] = [""] * n
    for i in range(n):
        t = raw_tags[i]
        if t == "code":
            continue
        if t == "zh":
            strong_lang[i] = "zh"
        elif t == "es_weak":
            strong_lang[i] = "es"
        elif t in ("en", "ja", "ko", "ru", "es", "fr", "de", "pt", "it") and raw_conf[i] >= 0.78:
            strong_lang[i] = t

    sig_pos = [i for i, s in enumerate(strong_lang) if s]
    sig_val = [strong_lang[i] for i in sig_pos]

    import bisect

    def local_block_lang(idx: int, half_win: int = 12) -> Tuple[str, float]:
        if not sig_pos:
            return (primary, 0.0)
        p = bisect.bisect_left(sig_pos, idx)
        lo = max(0, p - half_win)
        hi = min(len(sig_pos), p + half_win)
        if lo >= hi:
            return (primary, 0.0)
        c = Counter(sig_val[lo:hi])
        top_lang, top_cnt = c.most_common(1)[0]
        return (top_lang, top_cnt / (hi - lo))

    to_translate: List[int] = []
    counts: Counter[str] = Counter()
    lang_dist: Counter[str] = Counter()

    for i in range(n):
        tag = raw_tags[i]
        if tag == "code":
            counts["skip_code_or_asset"] += 1
            continue

        if tag == "zh":
            counts["skip_existing_zh"] += 1
            lang_dist["zh"] += 1
            continue

        if tag == "cjk_ambig":
            if primary == "ja":
                blk, ratio = local_block_lang(i)
                if blk == "zh" and ratio >= 0.6:
                    counts["skip_existing_zh"] += 1
                    lang_dist["zh"] += 1
                else:
                    to_translate.append(i)
                    counts["translate"] += 1
                    lang_dist["ja"] += 1
            else:
                counts["skip_existing_zh"] += 1
                lang_dist["zh"] += 1
            continue

        if primary in ("ja", "ko", "ru"):
            if tag == primary:
                to_translate.append(i)
                counts["translate"] += 1
                lang_dist[primary] += 1
            elif skip_secondary and tag in ("en", "latin_short") and _is_short_en_ui_label(keys[i]):
                to_translate.append(i)
                counts["translate"] += 1
                lang_dist["en_ui"] += 1
            else:
                if skip_secondary:
                    counts["skip_secondary_lang"] += 1
                    lang_dist[tag if tag != "latin_short" else "other_latin"] += 1
                else:
                    to_translate.append(i)
                    counts["translate"] += 1
                    lang_dist[tag] += 1
            continue

        if tag in ("ja", "ko", "ru"):
            if skip_secondary:
                counts["skip_secondary_lang"] += 1
                lang_dist[tag] += 1
            else:
                to_translate.append(i)
                counts["translate"] += 1
                lang_dist[tag] += 1
            continue

        blk_lang, blk_ratio = local_block_lang(i)

        if tag == primary:
            if skip_secondary and blk_lang != primary and blk_lang != "zh" and blk_ratio >= 0.85 and raw_conf[i] < 0.85:
                counts["skip_secondary_lang"] += 1
                lang_dist[blk_lang] += 1
            else:
                to_translate.append(i)
                counts["translate"] += 1
                lang_dist[primary] += 1
        elif tag in ("latin_short", "es_weak"):
            if skip_secondary and blk_lang != primary and blk_lang not in ("", "zh") and blk_ratio >= 0.55:
                counts["skip_secondary_lang"] += 1
                lang_dist[blk_lang] += 1
            elif skip_secondary and tag == "es_weak" and blk_lang != primary:
                counts["skip_secondary_lang"] += 1
                lang_dist["es"] += 1
            else:
                to_translate.append(i)
                counts["translate"] += 1
                lang_dist[primary] += 1
        else:
            if (
                skip_secondary
                and blk_lang == primary
                and not ES_HARD_RE.search(keys[i])
                and (
                    (blk_ratio >= 0.70 and raw_conf[i] < 0.65)
                    or (blk_ratio >= 0.85 and raw_conf[i] < 0.92 and len(keys[i].strip()) <= 35)
                )
            ):
                to_translate.append(i)
                counts["translate"] += 1
                lang_dist[primary] += 1
            elif skip_secondary:
                counts["skip_secondary_lang"] += 1
                lang_dist[tag] += 1
            else:
                to_translate.append(i)
                counts["translate"] += 1
                lang_dist[tag] += 1

    return ScanResult(
        primary_lang=primary,
        total=n,
        to_translate_indices=to_translate,
        counts=dict(counts),
        lang_distribution=dict(lang_dist.most_common()),
    )
