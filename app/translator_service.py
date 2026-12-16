"""
Zero-dependency Multi-Engine Translation & Windows Proxy Service for Official Claude Companion.
Supports:
  - Google Free Translate (default, zero config)
  - DeepSeek API
  - OpenAI API
  - Google Gemini API
  - DeepL API (auto Free :fx / Pro)
  - Custom OpenAI-compatible API (SiliconFlow / OpenRouter / Qwen / Ollama etc.)
"""

from collections import OrderedDict
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    import winreg
except ImportError:
    winreg = None


from paths import USER_DATA_DIR

ROOT_DIR = USER_DATA_DIR
CONFIG_PATH = os.path.join(USER_DATA_DIR, "config.json")
LEGACY_CONFIG_PATH = os.path.join(
    os.path.dirname(USER_DATA_DIR), "claude-bilingual-translator", "companion", "config.json"
)

DEFAULT_CONFIG = {
    "enabled": True,
    "enterToTranslate": True,
    "previewBeforeSend": False,
    "autoCaptureReplies": True,
    "autoClipboardTranslate": True,
    "displayMode": "bilingual",  # "bilingual" | "zh-only"
    "preserveCode": True,
    "autoSplitSideChat": True,
    "dockToClaude": True,
    "alwaysOnTop": True,
    "theme": "light",  # "light" | "dark"
    "engine": "google",
    "apiKey": "",
    "apiBaseUrl": "",
    "model": "",
    "customPrompt": "",
    "proxyUrl": "",
}

ENGINE_PRESETS = {
    "google": {
        "id": "google",
        "label": "Google 免费翻译（默认免配置）",
        "short": "Google",
        "needsKey": False,
        "defaultBaseUrl": "https://translate.googleapis.com",
        "defaultModel": "",
        "isLLM": False,
    },
    "deepseek": {
        "id": "deepseek",
        "label": "DeepSeek API（高性价比推荐）",
        "short": "DeepSeek",
        "needsKey": True,
        "defaultBaseUrl": "https://api.deepseek.com/v1",
        "defaultModel": "deepseek-chat",
        "isLLM": True,
    },
    "openai": {
        "id": "openai",
        "label": "OpenAI API",
        "short": "OpenAI",
        "needsKey": True,
        "defaultBaseUrl": "https://api.openai.com/v1",
        "defaultModel": "gpt-4o-mini",
        "isLLM": True,
    },
    "gemini": {
        "id": "gemini",
        "label": "Google Gemini API",
        "short": "Gemini",
        "needsKey": True,
        "defaultBaseUrl": "https://generativelanguage.googleapis.com/v1beta/openai",
        "defaultModel": "gemini-2.5-flash",
        "isLLM": True,
    },
    "deepl": {
        "id": "deepl",
        "label": "DeepL API（Free / Pro）",
        "short": "DeepL",
        "needsKey": True,
        "defaultBaseUrl": "",
        "defaultModel": "",
        "isLLM": False,
    },
    "custom": {
        "id": "custom",
        "label": "自定义 OpenAI 兼容 API（硅基流动/OpenRouter/Ollama等）",
        "short": "Custom",
        "needsKey": False,
        "defaultBaseUrl": "https://api.openai.com/v1",
        "defaultModel": "gpt-4o-mini",
        "isLLM": True,
    },
}


def normalize_config(raw=None):
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        cfg.update(raw)
    if cfg.get("engine") not in ENGINE_PRESETS:
        cfg["engine"] = "google"
    if cfg.get("displayMode") not in ("bilingual", "zh-only"):
        cfg["displayMode"] = "bilingual"
    if cfg.get("theme") not in ("light", "dark"):
        cfg["theme"] = "light"
    return cfg


def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                return normalize_config(json.load(f))
        except Exception:
            pass
    # First boot: inherit user's existing API settings from classic version if available
    if os.path.exists(LEGACY_CONFIG_PATH):
        try:
            with open(LEGACY_CONFIG_PATH, "r", encoding="utf-8") as f:
                inherited = normalize_config(json.load(f))
            save_config(inherited)
            return inherited
        except Exception:
            pass
    cfg = normalize_config()
    save_config(cfg)
    return cfg


def save_config(cfg):
    normalized = normalize_config(cfg)
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(normalized, f, ensure_ascii=False, indent=2)
    return normalized


# ---------------------------------------------------------------------------
# Language Detection & Markdown Segment Parsing
# ---------------------------------------------------------------------------

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
LATIN_RE = re.compile(r"[A-Za-z]")
FENCE_SPLIT_RE = re.compile(r"(```[\s\S]*?```)")


def strip_code_fences(text):
    return FENCE_SPLIT_RE.sub(" ", str(text or ""))


def contains_chinese(text, ignore_code_fences=True):
    sample = strip_code_fences(text) if ignore_code_fences else str(text or "")
    return bool(CJK_RE.search(sample))


def is_mostly_chinese(text):
    sample = strip_code_fences(text)
    cjk = len(CJK_RE.findall(sample))
    latin = len(LATIN_RE.findall(sample))
    if cjk == 0:
        return False
    if latin == 0:
        return True
    return cjk / (cjk + latin) >= 0.35


def has_translatable_english(text):
    sample = strip_code_fences(text)
    sample = re.sub(r"`[^`\n]+`", " ", sample)
    sample = re.sub(r"https?://\S+", " ", sample)
    if len(LATIN_RE.findall(sample)) < 3:
        return False
    return not is_mostly_chinese(sample)


def parse_markdown_segments(text):
    """Split raw Markdown into ordered prose paragraphs and code blocks."""
    segments = []
    parts = FENCE_SPLIT_RE.split(str(text or ""))
    for part in parts:
        if not part:
            continue
        if part.startswith("```") and part.endswith("```"):
            inner = part[3:-3]
            lang = ""
            if "\n" in inner:
                first_line, rest = inner.split("\n", 1)
                if re.match(r"^[A-Za-z0-9_+#.-]{1,24}$", first_line.strip()):
                    lang = first_line.strip()
                    inner = rest
            code_body = inner.strip("\r\n")
            if code_body:
                segments.append({"type": "code", "lang": lang, "text": code_body})
        else:
            # Split prose by blank lines into clean paragraphs
            for para in re.split(r"\n{2,}", part):
                cleaned = para.strip()
                if cleaned:
                    segments.append({"type": "text", "text": cleaned})
    return segments


def protect_inline_tokens(text):
    tokens = []

    def repl(match):
        idx = len(tokens)
        tokens.append(match.group(0))
        return f"ZXQPH{idx}ZXQ"

    shielded = str(text or "")
    shielded = re.sub(r"`[^`\n]+`", repl, shielded)
    shielded = re.sub(r"https?://[^\s)\]>\"']+", repl, shielded)
    shielded = re.sub(r"\$\$[\s\S]+?\$\$", repl, shielded)
    return shielded, tokens


def restore_inline_tokens(text, tokens):
    if not tokens:
        return text
    out = str(text or "")
    for i, orig in enumerate(tokens):
        pattern = re.compile(rf"(\s?)ZXQPH{i}ZXQ(\s?)", re.IGNORECASE)
        out = pattern.sub(lambda m, o=orig: f"{' ' if m.group(1) else ''}{o}{' ' if m.group(2) else ''}", out)
    return out


# ---------------------------------------------------------------------------
# Proxy Detection & HTTP Helper
# ---------------------------------------------------------------------------

def detect_windows_proxy():
    if not winreg:
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not enabled:
                return None
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
            return str(server).strip() or None
    except Exception:
        return None


def parse_proxy_url(raw, scheme="https"):
    if not raw:
        return None
    s = str(raw).strip()
    if "=" in s and "://" not in s:
        mapping = {}
        for part in s.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                mapping[k.strip().lower()] = v.strip()
        s = mapping.get(scheme) or mapping.get("https") or mapping.get("http") or ""
    if not s:
        return None
    if not re.match(r"^[a-zA-Z]+://", s):
        s = "http://" + s
    parsed = urllib.parse.urlparse(s)
    if parsed.scheme not in ("http", "https"):
        return None
    return s


def build_opener(target_url, proxy_override=""):
    parsed = urllib.parse.urlparse(target_url)
    host = (parsed.hostname or "").lower()
    handlers = []

    if host in ("localhost", "127.0.0.1", "::1"):
        handlers.append(urllib.request.ProxyHandler({}))
    else:
        raw_proxy = (proxy_override or "").strip()
        if not raw_proxy:
            raw_proxy = (
                os.environ.get("HTTPS_PROXY")
                or os.environ.get("https_proxy")
                or os.environ.get("HTTP_PROXY")
                or os.environ.get("http_proxy")
                or detect_windows_proxy()
                or ""
            )
        proxy_url = parse_proxy_url(raw_proxy, parsed.scheme)
        if proxy_url:
            handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
        else:
            handlers.append(urllib.request.ProxyHandler({}))

    ctx = ssl.create_default_context()
    handlers.append(urllib.request.HTTPSHandler(context=ctx))
    return urllib.request.build_opener(*handlers)


def http_json_request(url, method="GET", headers=None, json_body=None, proxy_override="", timeout=28):
    req_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/134.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
    }
    if headers:
        req_headers.update(headers)
    data = None
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    opener = build_opener(url, proxy_override=proxy_override)

    last_err = None
    for attempt in range(3):
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            body_preview = ""
            try:
                body_preview = e.read().decode("utf-8", errors="replace")[:200]
            except Exception:
                pass
            if e.code in (401, 403, 400, 404):
                raise RuntimeError(f"HTTP {e.code}: {body_preview or e.reason}")
            last_err = RuntimeError(f"HTTP {e.code}: {body_preview or e.reason}")
        except Exception as e:
            last_err = e
        if attempt < 2:
            time.sleep(0.45 * (attempt + 1))
    raise last_err


# ---------------------------------------------------------------------------
# Thread-Safe LRU Cache
# ---------------------------------------------------------------------------

class _LRUCache:
    def __init__(self, max_size=1200):
        self.max_size = max_size
        self._lock = threading.Lock()
        self._data = OrderedDict()

    def get(self, key):
        with self._lock:
            if key not in self._data:
                return None
            self._data.move_to_end(key)
            return self._data[key]

    def set(self, key, val):
        with self._lock:
            self._data[key] = val
            self._data.move_to_end(key)
            while len(self._data) > self.max_size:
                self._data.popitem(last=False)

    def clear(self):
        with self._lock:
            self._data.clear()


_CACHE = _LRUCache()


def clear_cache():
    _CACHE.clear()


def _cache_key(text, src, dst, cfg):
    sig = f"{cfg['engine']}|{cfg.get('model', '')}|{int(bool(cfg.get('preserveCode', True)))}|{cfg.get('customPrompt', '')}"
    return f"{sig}::{src}->{dst}::{text}"


# ---------------------------------------------------------------------------
# Engine Backends
# ---------------------------------------------------------------------------

def _split_long(text, max_chars=1700):
    if len(text) <= max_chars:
        return [text]
    chunks, cur = [], ""
    for part in re.split(r"(\n+)", text):
        if len(cur) + len(part) <= max_chars:
            cur += part
        else:
            if cur:
                chunks.append(cur)
            if len(part) <= max_chars:
                cur = part
            else:
                for i in range(0, len(part), max_chars):
                    chunks.append(part[i : i + max_chars])
                cur = ""
    if cur:
        chunks.append(cur)
    return chunks


def _google_raw(text, src, dst, proxy_override=""):
    if not text or not text.strip():
        return text
    sl = "zh-CN" if src in ("zh", "zh-CN") else ("en" if src == "en" else "auto")
    tl = "zh-CN" if dst in ("zh", "zh-CN") else "en"
    out = []
    for chunk in _split_long(text, 1700):
        q = urllib.parse.urlencode({"client": "gtx", "sl": sl, "tl": tl, "dt": "t", "q": chunk})
        url = f"https://translate.googleapis.com/translate_a/single?{q}"
        data = http_json_request(url, method="GET", proxy_override=proxy_override)
        if not isinstance(data, list) or not isinstance(data[0], list):
            raise RuntimeError("Google 翻译返回格式异常")
        out.append("".join((seg[0] or "") for seg in data[0] if isinstance(seg, list) and seg))
    return "".join(out)


def _google_single_shielded(text, src, dst, cfg):
    if not cfg.get("preserveCode", True):
        return _google_raw(text, src, dst, cfg.get("proxyUrl", ""))
    parts = FENCE_SPLIT_RE.split(text)
    out = []
    for part in parts:
        if not part:
            continue
        if (part.startswith("```") and part.endswith("```")) or not part.strip():
            out.append(part)
            continue
        lead = re.match(r"^\s*", part).group(0)
        trail = re.search(r"\s*$", part).group(0)
        core = part[len(lead) : len(part) - len(trail) if trail else len(part)]
        shielded, tokens = protect_inline_tokens(core)
        translated = _google_raw(shielded, src, dst, cfg.get("proxyUrl", ""))
        out.append(f"{lead}{restore_inline_tokens(translated, tokens)}{trail}")
    return "".join(out)


def _google_batch(texts, src, dst, cfg):
    sep = "ZXQ99SEPR99ZXQ"
    joiner = f"\n\n{sep}\n\n"
    results = [None] * len(texts)

    # Group simple non-fenced paragraphs into batches <= 1500 chars
    groups = []
    cur, cur_len = [], 0
    for i, t in enumerate(texts):
        if cfg.get("preserveCode", True) and "```" in t:
            results[i] = _google_single_shielded(t, src, dst, cfg)
            continue
        if cur and (cur_len + len(t) + len(joiner) > 1500 or len(cur) >= 8):
            groups.append(cur)
            cur, cur_len = [], 0
        cur.append(i)
        cur_len += len(t) + len(joiner)
    if cur:
        groups.append(cur)

    for grp in groups:
        if len(grp) == 1:
            idx = grp[0]
            results[idx] = _google_single_shielded(texts[idx], src, dst, cfg)
            continue
        shielded_list = []
        for idx in grp:
            if cfg.get("preserveCode", True):
                sh, toks = protect_inline_tokens(texts[idx])
            else:
                sh, toks = texts[idx], []
            shielded_list.append((idx, sh, toks))
        joined = joiner.join(item[1] for item in shielded_list)
        translated_joined = _google_raw(joined, src, dst, cfg.get("proxyUrl", ""))
        split_parts = re.split(rf"\s*{sep}\s*", translated_joined, flags=re.IGNORECASE)
        if len(split_parts) == len(shielded_list):
            for (idx, _sh, toks), piece in zip(shielded_list, split_parts):
                results[idx] = restore_inline_tokens(piece.strip(), toks)
        else:
            for idx in grp:
                results[idx] = _google_single_shielded(texts[idx], src, dst, cfg)
    return results


def _deepl_batch(texts, src, dst, cfg):
    api_key = (cfg.get("apiKey") or "").strip()
    if not api_key:
        raise RuntimeError("DeepL API Key 未配置，请在设置中填写")
    default_ep = (
        "https://api-free.deepl.com/v2/translate"
        if api_key.endswith(":fx")
        else "https://api.deepl.com/v2/translate"
    )
    endpoint = (cfg.get("apiBaseUrl") or "").strip() or default_ep
    target_lang = "ZH-HANS" if dst == "zh" else "EN-US"
    source_lang = "ZH" if src == "zh" else ("EN" if src == "en" else None)

    prepared = []
    flat_texts = []
    flat_refs = []
    for item_idx, text in enumerate(texts):
        if not cfg.get("preserveCode", True):
            parts = [{"type": "text", "val": text, "tokens": []}]
        else:
            parts = []
            for p in FENCE_SPLIT_RE.split(text):
                if not p:
                    continue
                if (p.startswith("```") and p.endswith("```")) or not p.strip():
                    parts.append({"type": "code", "val": p, "tokens": []})
                else:
                    sh, toks = protect_inline_tokens(p)
                    parts.append({"type": "text", "val": sh, "tokens": toks})
        prepared.append(parts)
        for p_idx, p in enumerate(parts):
            if p["type"] == "text" and p["val"].strip():
                flat_texts.append(p["val"])
                flat_refs.append((item_idx, p_idx))

    if not flat_texts:
        return list(texts)

    payload = {"text": flat_texts, "target_lang": target_lang}
    if source_lang:
        payload["source_lang"] = source_lang
    data = http_json_request(
        endpoint,
        method="POST",
        headers={"Authorization": f"DeepL-Auth-Key {api_key}"},
        json_body=payload,
        proxy_override=cfg.get("proxyUrl", ""),
    )
    translations = data.get("translations")
    if not isinstance(translations, list):
        raise RuntimeError("DeepL API 返回格式异常")
    for (item_idx, p_idx), item in zip(flat_refs, translations):
        part = prepared[item_idx][p_idx]
        part["out"] = restore_inline_tokens(item.get("text", part["val"]), part["tokens"])

    return ["".join(p["val"] if p["type"] == "code" else p.get("out", p["val"]) for p in parts) for parts in prepared]


def _llm_system_prompt(dst, cfg, is_batch):
    custom = (cfg.get("customPrompt") or "").strip()
    if dst == "en":
        direction = (
            "Translate the user's Chinese text into natural, clear, accurate English suitable as a prompt for Claude AI. "
            "Preserve exact intent, tone, constraints, Markdown formatting, fenced code blocks, inline code, identifiers, file paths, and URLs verbatim."
        )
    else:
        direction = (
            "Translate the English text into natural, idiomatic Simplified Chinese. Keep technical terms accurate and clear. "
            "Preserve Markdown formatting, fenced code blocks, inline code, identifiers, file paths, and URLs verbatim."
        )
    fmt = (
        "The user will provide a JSON array of strings. Return ONLY a valid JSON array of translated strings with the EXACT same length and order. No markdown fences or commentary."
        if is_batch
        else "Output ONLY the translated text directly. Do not add explanations, quotes, or prefixes."
    )
    return "\n\n".join(x for x in (direction, custom, fmt) if x)


def _call_openai_compatible(messages, cfg):
    preset = ENGINE_PRESETS.get(cfg["engine"], ENGINE_PRESETS["custom"])
    base = (cfg.get("apiBaseUrl") or "").strip() or preset["defaultBaseUrl"]
    base = base.rstrip("/")
    endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    model = (cfg.get("model") or "").strip() or preset["defaultModel"]
    api_key = (cfg.get("apiKey") or "").strip()

    if preset["needsKey"] and not api_key:
        raise RuntimeError(f"{preset['short']} API Key 未配置，请在设置中填写")
    if not model:
        raise RuntimeError("模型名称未配置，请在设置中填写")

    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    data = http_json_request(
        endpoint,
        method="POST",
        headers=headers,
        json_body={"model": model, "temperature": 0.2, "messages": messages},
        proxy_override=cfg.get("proxyUrl", ""),
    )
    try:
        return str(data["choices"][0]["message"]["content"]).strip()
    except Exception:
        raise RuntimeError(f"{preset['short']} 返回格式异常")


def _parse_json_array(raw, expected_len):
    s = str(raw or "").strip()
    m = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", s, re.IGNORECASE)
    if m:
        s = m.group(1).strip()

    for candidate in (s, s[s.find("[") : s.rfind("]") + 1] if "[" in s and "]" in s else ""):
        if not candidate:
            continue
        try:
            arr = json.loads(candidate)
            if isinstance(arr, list) and len(arr) == expected_len:
                return [str(v or "") for v in arr]
        except Exception:
            pass
    return None


def _llm_batch(texts, dst, cfg):
    if len(texts) == 1:
        sys_prompt = _llm_system_prompt(dst, cfg, False)
        return [_call_openai_compatible([{"role": "system", "content": sys_prompt}, {"role": "user", "content": texts[0]}], cfg)]

    results = [None] * len(texts)
    batches, cur, cur_len = [], [], 0
    for i, t in enumerate(texts):
        if cur and (cur_len + len(t) > 4000 or len(cur) >= 10):
            batches.append(cur)
            cur, cur_len = [], 0
        cur.append(i)
        cur_len += len(t)
    if cur:
        batches.append(cur)

    sys_batch = _llm_system_prompt(dst, cfg, True)
    sys_single = _llm_system_prompt(dst, cfg, False)

    for grp in batches:
        if len(grp) == 1:
            idx = grp[0]
            results[idx] = _call_openai_compatible(
                [{"role": "system", "content": sys_single}, {"role": "user", "content": texts[idx]}], cfg
            )
            continue
        arr_in = [texts[idx] for idx in grp]
        raw = _call_openai_compatible(
            [{"role": "system", "content": sys_batch}, {"role": "user", "content": json.dumps(arr_in, ensure_ascii=False)}],
            cfg,
        )
        parsed = _parse_json_array(raw, len(grp))
        if parsed is not None:
            for idx, val in zip(grp, parsed):
                results[idx] = val
        else:
            for idx in grp:
                results[idx] = _call_openai_compatible(
                    [{"role": "system", "content": sys_single}, {"role": "user", "content": texts[idx]}], cfg
                )
    return results


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def translate_batch(texts, src="auto", dst="zh", config=None):
    t0 = time.perf_counter()
    cfg = normalize_config(config)
    items = [str(x or "") for x in texts]
    if not items:
        return {"translations": [], "cachedCount": 0, "elapsedMs": 0}

    output = [None] * len(items)
    missing_idx = []
    missing_txt = []
    cached_count = 0

    for i, text in enumerate(items):
        if not text.strip():
            output[i] = text
            cached_count += 1
            continue
        hit = _CACHE.get(_cache_key(text, src, dst, cfg))
        if hit is not None:
            output[i] = hit
            cached_count += 1
        else:
            missing_idx.append(i)
            missing_txt.append(text)

    if missing_txt:
        engine = cfg["engine"]
        if engine == "google":
            translated = _google_batch(missing_txt, src, dst, cfg)
        elif engine == "deepl":
            translated = _deepl_batch(missing_txt, src, dst, cfg)
        else:
            translated = _llm_batch(missing_txt, dst, cfg)

        for idx, val in zip(missing_idx, translated):
            final_val = val if val is not None else items[idx]
            output[idx] = final_val
            _CACHE.set(_cache_key(items[idx], src, dst, cfg), final_val)

    return {
        "translations": output,
        "cachedCount": cached_count,
        "elapsedMs": int((time.perf_counter() - t0) * 1000),
    }


def translate_text(text, src="auto", dst="en", config=None):
    # Preserve verbatim Markdown quote lines (> ...) that do not contain Chinese when translating zh->en
    raw = str(text or "")
    if dst == "en" and "\n" in raw and re.search(r"(?m)^\s*>", raw):
        lines = raw.split("\n")
        blocks = []
        cur_type = None
        cur_lines = []
        for ln in lines:
            if not ln.strip():
                kind = "blank"
            elif bool(re.match(r"^\s*>", ln)) and not contains_chinese(ln, ignore_code_fences=False):
                kind = "quote"
            else:
                kind = "trans"
            if kind != cur_type and cur_lines:
                blocks.append((cur_type, "\n".join(cur_lines)))
                cur_lines = []
            cur_type = kind
            cur_lines.append(ln)
        if cur_lines:
            blocks.append((cur_type, "\n".join(cur_lines)))

        if any(k == "quote" for k, _ in blocks) and any(k == "trans" for k, _ in blocks):
            to_trans = [b for k, b in blocks if k == "trans" and contains_chinese(b)]
            if to_trans:
                res = translate_batch(to_trans, src=src, dst=dst, config=config)
                it = iter(res["translations"])
                rebuilt = []
                for k, b in blocks:
                    if k == "trans" and contains_chinese(b):
                        rebuilt.append(next(it))
                    else:
                        rebuilt.append(b)
                return {
                    "translation": "\n".join(rebuilt),
                    "cached": res["cachedCount"] == len(to_trans),
                    "elapsedMs": res["elapsedMs"],
                }

    res = translate_batch([text], src=src, dst=dst, config=config)
    return {
        "translation": res["translations"][0] if res["translations"] else "",
        "cached": res["cachedCount"] == 1,
        "elapsedMs": res["elapsedMs"],
    }
