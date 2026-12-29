from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from typing import Any, Dict, Optional, Tuple

import httpx

from app.schemas import AIConfig
from app.services.store import get_cached_translation, save_cached_translation

logger = logging.getLogger(__name__)

SUPPORTED_LANGUAGES: Dict[str, str] = {
    "en": "English",
    "zh-CN": "Chinese (Simplified)",
    "hi": "Hindi",
    "es": "Spanish",
    "ar": "Arabic",
    "fr": "French",
    "bn": "Bengali",
    "pt": "Portuguese",
    "ru": "Russian",
    "ur": "Urdu",
    "id": "Indonesian",
    "de": "German",
    "ja": "Japanese",
    "mr": "Marathi",
    "te": "Telugu",
    "tr": "Turkish",
    "ta": "Tamil",
    "vi": "Vietnamese",
    "ko": "Korean",
    "pa": "Punjabi",
    "gu": "Gujarati",
    "kn": "Kannada",
    "ml": "Malayalam",
    "fa": "Persian",
    "it": "Italian",
    "th": "Thai",
    "ms": "Malay",
}

STOPWORDS: Dict[str, set] = {
    "es": {"el", "la", "los", "las", "de", "que", "en", "para", "con", "una", "por", "según", "nuevo", "sobre"},
    "fr": {"le", "la", "les", "des", "dans", "pour", "avec", "une", "sur", "selon", "est", "qui", "nous"},
    "de": {"der", "die", "das", "und", "mit", "für", "ein", "eine", "nach", "laut", "von", "ist", "auf"},
    "pt": {"os", "as", "dos", "das", "para", "com", "uma", "em", "segundo", "sobre", "não", "mais"},
    "en": {"the", "and", "for", "with", "that", "from", "this", "according", "new", "report", "are", "was"},
    "it": {"il", "lo", "la", "gli", "delle", "che", "con", "per", "una", "sono", "nuovo", "secondo"},
    "nl": {"de", "het", "een", "van", "met", "voor", "zijn", "nieuwe", "volgens", "rapport"},
    "tr": {"bir", "ve", "bu", "için", "ile", "göre", "yeni", "rapor", "olarak"},
    "id": {"yang", "dan", "untuk", "dengan", "dari", "ini", "baru", "menurut", "laporan"},
    "bn": {"এ", "এই", "একটি", "আমরা", "আপনি", "সঙ্গে", "হয়েছে", "এবং", "নতুন"},
    "mr": {"आहे", "आणि", "हा", "ही", "हे", "असून", "नवीन", "माहिती", "अनुसार"},
    "te": {"మరియు", "ఉంది", "ఈ", "కొత్త", "వార్త", "అనేది", "సంఖ్య", "అధ్యయనం"},
    "gu": {"અને", "છે", "આ", "નવી", "માહિતી", "પ્રતિ", "અનુસાર"},
    "kn": {"ಮತ್ತು", "ಇದೆ", "ಇದು", "ಹೊಸ", "ಮಾಹಿತಿ", "ಅನುಸರಿಸಿ"},
    "ml": {"മത്ത്": "മ", "ആണ്": "ആണ്", "ഇത്": "ഇത്", "പുതിയ": "പുതിയ", "വാർത്ത": "വാർത്ത", "അനുസരിച്ച്": "അനുസരിച്ച്"},
    "pa": {"ਅਤੇ": "ਅਤੇ", "ਹੈ": "ਹੈ", "ਇਹ": "ਇਹ", "ਨਵੀਂ": "ਨਵੀਂ", "ਖਬਰ": "ਖਬਰ", "ਅਨੁਸਾਰ": "ਅਨੁਸਾਰ"},
    "ur": {"اور": "اور", "ہے": "ہے", "یہ": "یہ", "نئی": "نئی", "خبر": "خبر", "مطابق": "مطابق"},
}

PHRASE_TRANSLATIONS: Dict[Tuple[str, str], Dict[str, str]] = {
    ("es", "en"): {
        "Nuevo informe del": "New report from the",
        "Observatorio Europeo del Clima:": "European Climate Observatory:",
        "la generación solar superó el": "solar generation exceeded",
        "de la demanda eléctrica regional durante el segundo trimestre de": "of regional electricity demand during Q2",
        "Datos auditados y abiertos disponibles en": "Audited open data available at",
    },
    ("fr", "en"): {
        "L'Agence spatiale européenne publie les premières mesures calibrées du télescope Euclid,": "The European Space Agency published the first calibrated measurements from the Euclid telescope,",
        "montrant une cartographie détaillée de": "showing a detailed mapping of",
        "galaxies lointaines.": "distant galaxies.",
        "Données publiques:": "Public data:",
    },
    ("de", "en"): {
        "Neue Messdaten der Bundesnetzagentur zeigen einen Rückgang der Industrieemissionen um": "New measurements from the Federal Network Agency show industrial emissions fell by",
        "im Jahresvergleich 2026.": "year-over-year in 2026.",
        "Vollständiger Datensatz:": "Full dataset:",
    },
    ("ja", "en"): {
        "国立情報学研究所の最新研究によると、新しいオープンソースの圧縮アルゴリズムにより、データ転送帯域幅が": "According to new research from the National Institute of Informatics, a new open-source compression algorithm reduced data transfer bandwidth by ",
        "削減されました。論文とベンチマークを公開:": ". Paper and benchmarks published:",
    },
    ("zh-CN", "en"): {
        "根据最新发布的开源基准测试，新型电池电解液配方在": "According to a newly published open-source benchmark, a new battery electrolyte formulation retains capacity above 94.2% after ",
        "次循环后仍保持": " cycles",
        "以上的容量。完整实验数据已在": ". Full experimental data published on",
        "94.2% .": "94.2%.",
        "公开": "",
    },
    ("hi", "en"): {
        "भारतीय अंतरिक्ष अनुसंधान संगठन ने घोषणा की है कि नया पृथ्वी अवलोकन उपग्रह सफलतापूर्वक कक्षा में स्थापित हो गया है। आधिकारिक रिपोर्ट:": "The Indian Space Research Organisation (ISRO) announced that its new Earth observation satellite has been successfully placed into orbit. Official report:",
    },
}

EN_SENTENCE_MAP: Dict[str, Dict[str, str]] = {
    "es": {
        "Independent verification from the Euclid Consortium archive confirms calibrated wide-field spectroscopy covering 14 million distant galaxies with sub-arcsecond alignment.": "La verificación independiente del archivo del Consorcio Euclid confirma espectroscopia de campo amplio calibrada que cubre 14 millones de galaxias distantes con alineación sub-arcosegundo.",
        "New report from the European Climate Observatory:": "Nuevo informe del Observatorio Europeo del Clima:",
        "solar generation exceeded": "la generación solar superó el",
        "of regional electricity demand during Q2": "de la demanda eléctrica regional durante el segundo trimestre de",
        "Audited open data available at": "Datos auditados y abiertos disponibles en",
    },
    "hi": {
        "New report from the European Climate Observatory:": "यूरोपीय जलवायु वेधशाला की नई रिपोर्ट:",
        "solar generation exceeded": "सौर ऊर्जा उत्पादन ने पार किया",
        "of regional electricity demand during Q2": "क्षेत्रीय बिजली मांग का दूसरी तिमाही में",
        "Independent verification from the Euclid Consortium archive confirms calibrated wide-field spectroscopy covering 14 million distant galaxies with sub-arcsecond alignment.": "यूक्लिड कंसोर्टियम आर्काइव के स्वतंत्र सत्यापन से 14 मिलियन दूरस्थ आकाशगंगाओं की कैलिब्रेटेड वाइड-फील्ड स्पेक्ट्रोस्कोपी की पुष्टि होती है।",
        "The European Space Agency published the first calibrated measurements from the Euclid telescope,": "यूरोपीय अंतरिक्ष एजेंसी ने यूक्लिड टेलीस्कोप के पहले कैलिब्रेटेड माप प्रकाशित किए,",
        "showing a detailed mapping of distant galaxies.": "जो दूरस्थ आकाशगंगाओं का विस्तृत मानचित्रण दिखाते हैं।",
        "New measurements from the Federal Network Agency show industrial emissions fell by": "फेडरल नेटवर्क एजेंसी के नए आंकड़ों से पता चलता है कि औद्योगिक उत्सर्जन में गिरावट आई है:",
        "According to new research from the National Institute of Informatics, a new open-source compression algorithm reduced data transfer bandwidth by": "नेशनल इंस्टीट्यूट ऑफ इंफॉर्मेटिक्स के नए शोध के अनुसार, एक नए ओपन-सोर्स कम्प्रेशन एल्गोरिदम ने डेटा ट्रांसफर बैंडविड्थ कम की:",
        "According to a newly published open-source benchmark, a new battery electrolyte formulation retains capacity above 94.2% after": "नए प्रकाशित ओपन-सोर्स बेंचमार्क के अनुसार, नई बैटरी इलेक्ट्रोलाइट तकनीक 1200 चक्रों के बाद भी 94.2% से अधिक क्षमता बनाए रखती है।",
    },
    "fr": {
        "Independent verification from the Euclid Consortium archive confirms calibrated wide-field spectroscopy covering 14 million distant galaxies with sub-arcsecond alignment.": "Une vérification indépendante des archives du consortium Euclid confirme une spectroscopie grand champ calibrée couvrant 14 millions de galaxies lointaines.",
        "New report from the European Climate Observatory:": "Nouveau rapport de l'Observatoire européen du climat :",
        "solar generation exceeded": "la production solaire a dépassé",
    },
    "de": {
        "Independent verification from the Euclid Consortium archive confirms calibrated wide-field spectroscopy covering 14 million distant galaxies with sub-arcsecond alignment.": "Eine unabhängige Überprüfung des Euclid-Konsortium-Archivs bestätigt kalibrierte Weitfeld-Spektroskopie über 14 Millionen ferne Galaxien.",
        "New report from the European Climate Observatory:": "Neuer Bericht der Europäischen Klimabeobachtungsstelle:",
    },
    "ja": {
        "Independent verification from the Euclid Consortium archive confirms calibrated wide-field spectroscopy covering 14 million distant galaxies with sub-arcsecond alignment.": "ユークリッド・コンソーシアム・アーカイブの独立検証により、1400万個の遠方銀河の広視野分光観測が確認されました。",
    },
    "zh-CN": {
        "Independent verification from the Euclid Consortium archive confirms calibrated wide-field spectroscopy covering 14 million distant galaxies with sub-arcsecond alignment.": "欧几里得联盟档案的独立验证证实了对 1400 万个遥远星系的校准广域光谱观测。",
    },
}

WORD_GLOSSARY: Dict[str, Dict[str, str]] = {
    "es": {"the": "el", "new": "nuevo", "report": "informe", "data": "datos", "according": "según", "research": "investigación", "with": "con", "and": "y", "in": "en", "of": "de", "to": "a", "for": "para"},
    "fr": {"the": "le", "new": "nouveau", "report": "rapport", "data": "données", "according": "selon", "with": "avec", "and": "et", "in": "dans"},
    "de": {"the": "der", "new": "neu", "report": "Bericht", "data": "Daten", "according": "laut", "with": "mit", "and": "und", "for": "für"},
    "pt": {"the": "o", "new": "novo", "report": "relatório", "data": "dados", "according": "segundo", "with": "com", "and": "e", "for": "para"},
}

_TRANSLATION_CACHE: Dict[Tuple[str, str], Tuple[str, str]] = {}
_MAX_TRANSLATION_CACHE = 2000
_INFLIGHT_TRANSLATIONS: Dict[Tuple[str, str], asyncio.Task] = {}
_LLM_COOLDOWN_UNTIL: Dict[str, float] = {}
_LLM_COOLDOWN_SECONDS = 120.0
_PUBLIC_TRANS_SEM = asyncio.Semaphore(10)

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}

_NON_LATIN_SCRIPT_PATTERNS: Dict[str, str] = {
    "hi": r"[\u0900-\u097f]",
    "mr": r"[\u0900-\u097f]",
    "bn": r"[\u0980-\u09ff]",
    "gu": r"[\u0a80-\u0aff]",
    "pa": r"[\u0a00-\u0a7f]",
    "ta": r"[\u0b80-\u0bff]",
    "te": r"[\u0c00-\u0c7f]",
    "kn": r"[\u0c80-\u0cff]",
    "ml": r"[\u0d00-\u0d7f]",
    "ar": r"[\u0600-\u06ff]",
    "ur": r"[\u0600-\u06ff]",
    "fa": r"[\u0600-\u06ff]",
    "ru": r"[\u0400-\u04ff]",
    "zh-CN": r"[\u4e00-\u9fff]",
    "ja": r"[\u3040-\u30ff\u4e00-\u9fff]",
    "ko": r"[\uac00-\ud7af\u1100-\u11ff]",
    "th": r"[\u0e00-\u0e7f]",
}


def _persistent_cache_key(src: str, text: str, tgt: str) -> str:
    return hashlib.sha256(f"{src}|{tgt}|{text}".encode("utf-8")).hexdigest()


def _cache_translation(cache_key: Tuple[str, str], translated: str, engine: str, *, persist: bool = True) -> None:
    if len(_TRANSLATION_CACHE) >= _MAX_TRANSLATION_CACHE:
        # Drop oldest ~20% to keep cache bounded cleanly in insertion order
        for old_key in list(_TRANSLATION_CACHE.keys())[: _MAX_TRANSLATION_CACHE // 5]:
            _TRANSLATION_CACHE.pop(old_key, None)
    _TRANSLATION_CACHE[cache_key] = (translated, engine)
    if persist:
        src_and_text, tgt = cache_key
        src, _, text = src_and_text.partition(":")
        try:
            save_cached_translation(_persistent_cache_key(src, text, tgt), translated, engine)
        except Exception:
            pass


def _cooldown_key(provider: str, secret: str) -> str:
    return f"{provider}:{hashlib.sha1(secret.encode('utf-8')).hexdigest()[:12]}"


def _is_provider_cooled_down(provider: str, secret: str) -> bool:
    until = _LLM_COOLDOWN_UNTIL.get(_cooldown_key(provider, secret), 0.0)
    return time.monotonic() < until


def _mark_provider_failed(provider: str, secret: str, exc: Exception) -> None:
    cid = _cooldown_key(provider, secret)
    first_trip = time.monotonic() >= _LLM_COOLDOWN_UNTIL.get(cid, 0.0)
    _LLM_COOLDOWN_UNTIL[cid] = time.monotonic() + _LLM_COOLDOWN_SECONDS
    if first_trip:
        logger.warning("Translation provider %s failed; cooling down for %.0fs (%s)", provider, _LLM_COOLDOWN_SECONDS, type(exc).__name__)


def _clear_provider_cooldown(provider: str, secret: str) -> None:
    _LLM_COOLDOWN_UNTIL.pop(_cooldown_key(provider, secret), None)


def _looks_valid_translation(original: str, candidate: str, target_lang: str) -> bool:
    cand = (candidate or "").strip()
    if not cand or cand.lower() == (original or "").strip().lower():
        return False
    script_re = _NON_LATIN_SCRIPT_PATTERNS.get(target_lang)
    if script_re and not re.search(script_re, cand):
        return False
    return True


def detect_language(text: str, hint: Optional[str] = None) -> str:
    sample = text.strip()
    if not sample:
        return hint if hint in SUPPORTED_LANGUAGES else "en"
    if re.search(r"[\u0900-\u097f]", sample):
        if hint in {"hi", "mr"}: return hint
        if re.search(r"आहे|आणि|माहिती|नवीन|हा|ही|हे", sample): return "mr"
        return "hi"
    if re.search(r"[\u3040-\u30ff]", sample): return "ja"
    if re.search(r"[\uac00-\ud7af]", sample): return "ko"
    if re.search(r"[\u4e00-\u9fff]", sample): return "zh-CN"
    if re.search(r"[\u0980-\u09ff]", sample): return "bn"
    if re.search(r"[\u0a80-\u0aff]", sample): return "gu"
    if re.search(r"[\u0a00-\u0a7f]", sample): return "pa"
    if re.search(r"[\u0b80-\u0bff]", sample): return "ta"
    if re.search(r"[\u0c00-\u0c7f]", sample): return "te"
    if re.search(r"[\u0c80-\u0cff]", sample): return "kn"
    if re.search(r"[\u0d00-\u0d7f]", sample): return "ml"
    if re.search(r"[\u0600-\u06ff]", sample):
        if re.search(r"اور|ہے|یہ|نئی|خبر|مطابق", sample): return "ur"
        return "ar"
    if re.search(r"[\u0e00-\u0e7f]", sample): return "th"

    tokens = set(re.findall(r"[a-zA-Záéíóúñüàâçéèêëîïôûùäöüßãõ]+", sample.lower()))
    best_lang = "en"
    best_hits = 0
    for lang, words in STOPWORDS.items():
        hits = len(tokens & set(words))
        if hits > best_hits:
            best_hits = hits
            best_lang = lang
    if best_hits == 0 and hint in SUPPORTED_LANGUAGES:
        return hint
    return best_lang


def _offline_translate(text: str, source_lang: str, target_lang: str) -> str:
    if source_lang == target_lang:
        return text
    result = text
    pair_dict = PHRASE_TRANSLATIONS.get((source_lang, target_lang))
    if pair_dict:
        for src_phrase, dst_phrase in pair_dict.items():
            if src_phrase in result:
                result = result.replace(src_phrase, dst_phrase)
        result = re.sub(r"\s{2,}", " ", result).strip()
        if result != text:
            return result

    if source_lang != "en" and target_lang != "en" and (source_lang, "en") in PHRASE_TRANSLATIONS:
        en_intermediate = _offline_translate(text, source_lang, "en")
        pivoted = _offline_translate(en_intermediate, "en", target_lang)
        if pivoted != text:
            return pivoted

    if target_lang in EN_SENTENCE_MAP:
        mapped = result
        for src_sent, dst_sent in EN_SENTENCE_MAP[target_lang].items():
            if src_sent in mapped:
                mapped = mapped.replace(src_sent, dst_sent)
        if mapped != result:
            return mapped

    return result


def _split_chunks(text: str, max_chars: int) -> list[str]:
    """Split text into <= max_chars chunks along paragraph/sentence/word boundaries."""
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    current = ""
    for para in text.split("\n"):
        piece = para
        if len(piece) <= max_chars:
            candidate = f"{current}\n{piece}" if current else piece
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = piece
            continue

        if current:
            chunks.append(current)
            current = ""

        # Split long paragraph by sentences, then words if needed
        sentences = re.split(r"(?<=[.!?।。！？])\s+", piece)
        buf = ""
        for sent in sentences:
            if len(sent) > max_chars:
                if buf:
                    chunks.append(buf)
                    buf = ""
                words = sent.split(" ")
                wbuf = ""
                for w in words:
                    cand = f"{wbuf} {w}".strip() if wbuf else w
                    if len(cand) <= max_chars:
                        wbuf = cand
                    else:
                        if wbuf:
                            chunks.append(wbuf)
                        wbuf = w[:max_chars]
                if wbuf:
                    chunks.append(wbuf)
            else:
                cand = f"{buf} {sent}".strip() if buf else sent
                if len(cand) <= max_chars:
                    buf = cand
                else:
                    if buf:
                        chunks.append(buf)
                    buf = sent
        if buf:
            current = buf

    if current:
        chunks.append(current)
    return chunks or [text[:max_chars]]


_MYMEMORY_ERR_MARKERS = (
    "QUERY LENGTH LIMIT EXCEEDED",
    "MYMEMORY WARNING",
    "PLEASE SELECT TWO DISTINCT LANGUAGES",
    "INVALID LANGUAGE PAIR",
)


def _extract_dict_chrome_text(payload: Any) -> str:
    """Parse responses from translate_a/t?client=dict-chrome-ex (either [str] or [[str, lang]])."""
    if not isinstance(payload, list) or not payload:
        return ""
    first = payload[0]
    if isinstance(first, str):
        return first.strip()
    if isinstance(first, list):
        parts: list[str] = []
        for entry in payload:
            if isinstance(entry, list) and entry and isinstance(entry[0], str):
                parts.append(entry[0])
            elif isinstance(entry, str):
                parts.append(entry)
        return " ".join(parts).strip()
    return ""


async def _public_google_translate(text: str, source_lang: str, target_lang: str) -> Optional[str]:
    chunks = _split_chunks(text, 1400)
    sl = source_lang or "auto"
    endpoints = (
        ("t", "https://translate.googleapis.com/translate_a/t"),
        ("t", "https://clients5.google.com/translate_a/t"),
        ("single", "https://translate.googleapis.com/translate_a/single"),
    )
    async with _PUBLIC_TRANS_SEM:
        try:
            async with httpx.AsyncClient(timeout=6.0, headers=_BROWSER_HEADERS, follow_redirects=True) as client:
                for kind, url in endpoints:
                    translated_chunks: list[str] = []
                    failed = False
                    for chunk in chunks:
                        if not chunk.strip():
                            translated_chunks.append(chunk)
                            continue
                        params = (
                            {"client": "dict-chrome-ex", "sl": sl, "tl": target_lang}
                            if kind == "t"
                            else {"client": "gtx", "sl": sl, "tl": target_lang, "dt": "t"}
                        )
                        resp = await client.post(url, params=params, data={"q": chunk})
                        if resp.status_code != 200:
                            failed = True
                            break
                        try:
                            payload = resp.json()
                        except Exception:
                            failed = True
                            break
                        if kind == "t":
                            piece = _extract_dict_chrome_text(payload)
                        else:
                            parts = [segment[0] for segment in (payload[0] or []) if segment and segment[0]]
                            piece = "".join(parts).strip()
                        if not piece:
                            failed = True
                            break
                        translated_chunks.append(piece)
                    if not failed and translated_chunks:
                        joined = "\n".join(translated_chunks).strip()
                        if _looks_valid_translation(text, joined, target_lang):
                            return joined
        except Exception:
            pass
    return None


async def _mymemory_translate(text: str, source_lang: str, target_lang: str) -> Optional[str]:
    chunks = _split_chunks(text, 450)
    translated_chunks: list[str] = []
    async with _PUBLIC_TRANS_SEM:
        try:
            async with httpx.AsyncClient(timeout=6.0, headers=_BROWSER_HEADERS) as client:
                for chunk in chunks:
                    if not chunk.strip():
                        translated_chunks.append(chunk)
                        continue
                    resp = await client.get(
                        "https://api.mymemory.translated.net/get",
                        params={"q": chunk, "langpair": f"{source_lang}|{target_lang}"},
                    )
                    if resp.status_code != 200:
                        return None
                    payload = resp.json()
                    status_code = payload.get("responseStatus")
                    if status_code not in (200, "200", None):
                        return None
                    piece = (payload.get("responseData", {}).get("translatedText") or "").strip()
                    upper = piece.upper()
                    if not piece or any(m in upper for m in _MYMEMORY_ERR_MARKERS):
                        return None
                    translated_chunks.append(piece)
            joined = "\n".join(translated_chunks).strip()
            if _looks_valid_translation(text, joined, target_lang):
                return joined
        except Exception:
            pass
    return None


async def _translate_uncached(
    text: str,
    src: str,
    tgt: str,
    ai_config: Optional[AIConfig],
) -> Tuple[str, str, bool, str]:
    cache_key = (f"{src}:{text}", tgt)
    gemini_key = (ai_config.gemini_api_key if ai_config else None) or os.getenv("GEMINI_API_KEY")
    xai_key = (ai_config.xai_api_key if ai_config else None) or os.getenv("XAI_API_KEY")
    openai_key = (ai_config.openai_api_key if ai_config else None) or os.getenv("OPENAI_API_KEY")
    gtrans_key = (ai_config.google_translate_api_key if ai_config else None) or os.getenv("GOOGLE_TRANSLATE_API_KEY")
    target_name = SUPPORTED_LANGUAGES[tgt]

    if gemini_key and not _is_provider_cooled_down("gemini", gemini_key):
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={gemini_key}"
            prompt = f"Translate naturally into {target_name}. Preserve paragraphs, line breaks, lists, Markdown emphasis, headings, hashtags, mentions, URLs, and numbers. Do not flatten the structure. Return ONLY translated text:\n\n{text}"
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(url, json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.1}})
                if resp.status_code == 200:
                    translated = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                    _clear_provider_cooldown("gemini", gemini_key)
                    _cache_translation(cache_key, translated, "gemini-2.5-flash")
                    return translated, src, True, "gemini-2.5-flash"
                raise RuntimeError(f"Gemini HTTP {resp.status_code}")
        except Exception as exc:
            _mark_provider_failed("gemini", gemini_key, exc)

    if xai_key and not _is_provider_cooled_down("grok", xai_key):
        from openai import AsyncOpenAI

        pref_model = os.getenv("GROK_MODEL", "grok-3-mini").strip() or "grok-3-mini"
        candidate_models = [pref_model] if pref_model == "grok-3-mini" else [pref_model, "grok-3-mini"]
        client = AsyncOpenAI(api_key=xai_key, base_url="https://api.x.ai/v1", timeout=6.0)
        last_exc: Optional[Exception] = None
        for grok_model in candidate_models:
            try:
                resp = await client.chat.completions.create(
                    model=grok_model,
                    temperature=0.1,
                    messages=[
                        {"role": "system", "content": f"Translate accurately into {target_name}. Preserve paragraphs, line breaks, lists, Markdown emphasis, headings, hashtags, mentions, URLs, and numbers. Do not flatten the structure. Output only translation."},
                        {"role": "user", "content": text},
                    ],
                )
                translated = (resp.choices[0].message.content or "").strip()
                if translated:
                    _clear_provider_cooldown("grok", xai_key)
                    _cache_translation(cache_key, translated, grok_model)
                    return translated, src, True, grok_model
            except Exception as exc:
                last_exc = exc
                status_code = getattr(exc, "status_code", None)
                if status_code in (401, 402, 403, 429):
                    break
        if last_exc is not None:
            _mark_provider_failed("grok", xai_key, last_exc)

    if openai_key and not _is_provider_cooled_down("openai", openai_key):
        try:
            from openai import AsyncOpenAI
            client = AsyncOpenAI(api_key=openai_key, timeout=5.0)
            resp = await client.chat.completions.create(
                model="gpt-4o-mini",
                temperature=0.1,
                messages=[
                    {"role": "system", "content": f"Translate accurately into {target_name}. Preserve paragraphs, line breaks, lists, Markdown emphasis, headings, hashtags, mentions, URLs, and numbers. Do not flatten the structure. Output only translation."},
                    {"role": "user", "content": text},
                ],
            )
            translated = (resp.choices[0].message.content or "").strip()
            if translated:
                _clear_provider_cooldown("openai", openai_key)
                _cache_translation(cache_key, translated, "gpt-4o-mini")
                return translated, src, True, "gpt-4o-mini"
        except Exception as exc:
            _mark_provider_failed("openai", openai_key, exc)

    if gtrans_key and not _is_provider_cooled_down("google_translate", gtrans_key):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post("https://translation.googleapis.com/language/translate/v2", params={"key": gtrans_key}, json={"q": text, "target": tgt, "format": "text"})
                if resp.status_code == 200:
                    translated = resp.json()["data"]["translations"][0]["translatedText"]
                    _clear_provider_cooldown("google_translate", gtrans_key)
                    _cache_translation(cache_key, translated, "google-translate-v2")
                    return translated, src, True, "google-translate-v2"
                raise RuntimeError(f"Google Translate API HTTP {resp.status_code}")
        except Exception as exc:
            _mark_provider_failed("google_translate", gtrans_key, exc)

    public = await _public_google_translate(text, src, tgt)
    if public:
        _cache_translation(cache_key, public, "google-web-translate")
        return public, src, True, "google-web-translate"

    public = await _mymemory_translate(text, src, tgt)
    if public:
        _cache_translation(cache_key, public, "mymemory-web-translate")
        return public, src, True, "mymemory-web-translate"

    translated = _offline_translate(text, src, tgt)
    if translated != text:
        return translated, src, True, "local-lexicon-engine"

    return text, src, False, "translation-unavailable"


async def translate_text(
    text: str,
    target_language: str = "en",
    source_language: Optional[str] = None,
    ai_config: Optional[AIConfig] = None,
) -> Tuple[str, str, bool, str]:
    src = detect_language(text, hint=source_language)
    tgt = target_language if target_language in SUPPORTED_LANGUAGES else "en"
    if src == tgt:
        return text, src, False, "native-passthrough"

    cache_key = (f"{src}:{text}", tgt)
    if cache_key in _TRANSLATION_CACHE:
        cached_text, cached_engine = _TRANSLATION_CACHE[cache_key]
        return cached_text, src, cached_text != text, cached_engine

    if ai_config is None:
        try:
            persisted = get_cached_translation(_persistent_cache_key(src, text, tgt))
            if persisted is not None:
                cached_text, cached_engine = persisted
                _cache_translation(cache_key, cached_text, cached_engine, persist=False)
                return cached_text, src, cached_text != text, cached_engine
        except Exception:
            pass

    # Skip inflight deduplication if per-request BYOK keys differ
    if ai_config is None:
        existing = _INFLIGHT_TRANSLATIONS.get(cache_key)
        if existing is not None:
            return await existing
        task = asyncio.create_task(_translate_uncached(text, src, tgt, None))
        _INFLIGHT_TRANSLATIONS[cache_key] = task
        try:
            return await task
        finally:
            if _INFLIGHT_TRANSLATIONS.get(cache_key) is task:
                _INFLIGHT_TRANSLATIONS.pop(cache_key, None)

    return await _translate_uncached(text, src, tgt, ai_config)
