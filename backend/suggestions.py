"""Heuristic, fully local clip recommendation engine.

No external services or language models are used here: the transcript is
analysed with deterministic text heuristics (sentence-boundary windows of
30-60 seconds scored for hook strength, insight, completeness, speech density
and topic cohesion). Suggestions are recommendations for review only.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime, timezone

from . import config

# --------------------------------------------------------------------------- #
# Word lists
# --------------------------------------------------------------------------- #
STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "you", "your", "yours", "are", "was", "were", "have",
    "has", "had", "not", "but", "they", "them", "their", "theirs", "what", "when", "where", "which",
    "who", "whom", "why", "how", "from", "into", "about", "would", "could", "should", "there", "here",
    "then", "than", "been", "being", "will", "just", "like", "really", "very", "much", "many", "some",
    "any", "all", "can", "cant", "dont", "doesnt", "didnt", "isnt", "arent", "wont", "im", "ive", "id",
    "ill", "youre", "youve", "youll", "thats", "theres", "whats", "lets", "its", "our", "ours", "out",
    "also", "because", "get", "got", "going", "know", "think", "want", "make", "made", "see", "say",
    "said", "says", "one", "two", "now", "even", "still", "way", "thing", "things", "people", "time",
    "yeah", "okay", "ok", "right", "well", "actually", "basically", "literally", "mean", "kind", "sort",
}

QUESTION_WORDS = {
    "why", "how", "what", "what's", "whats", "who", "who's", "when", "where", "which", "whose",
    "is", "are", "do", "does", "did", "can", "could", "should", "would", "have", "has", "will",
}

WEAK_STARTERS = {
    "so", "and", "but", "because", "which", "that", "or", "also", "then", "well", "yeah", "okay", "ok",
    "um", "uh", "erm", "like", "i", "we", "they", "he", "she", "it", "you", "right", "basically",
    "actually", "literally", "anyway", "anyways", "plus", "plus,", "now",
}

STRONG_STARTERS = {
    "why", "how", "what", "imagine", "listen", "stop", "nobody", "everyone", "most", "here's", "heres",
    "the", "there", "this", "that", "if", "never", "always", "every", "everybody", "some", "no",
    "one", "two", "three", "million", "billion", "percent",
}

HOOK_PHRASES = [
    "here's the thing", "here's why", "here's what", "here is the", "the truth is", "the truth about",
    "the problem is", "the reason is", "the reason why", "nobody tells you", "nobody talks about",
    "most people think", "most people don't", "most people dont", "what if", "this is why", "that's why",
    "thats why", "the biggest", "the secret", "the real", "let me tell you", "i'll tell you", "ill tell you",
    "the thing is", "turns out", "listen to me", "imagine this", "imagine you", "stop and think",
    "the shocking", "the crazy thing", "the scary thing", "the truth",
]

INSIGHT_PHRASES = [
    "actually", "in fact", "the truth", "nobody tells you", "most people think", "surprising", "shocking",
    "secret", "mistake", "wrong", "myth", "here's why", "turns out", "problem is", "thing is",
    "real reason", "the key", "the point is", "understand this", "which means", "the result",
    "the consequence", "the danger", "the risk", "the difference", "that's the problem",
    "thats the problem", "that's the reason", "the trick", "the scam", "the lie", "the truth is",
    "let me explain", "let me break", "for example", "for instance", "on the other hand", "however",
]

SURPRISE_WORDS = [
    "surprising", "shocking", "secret", "mistake", "wrong", "myth", "nobody", "never", "always",
    "biggest", "worst", "best", "crazy", "insane", "wild", "unbelievable", "hidden", "lie", "lies",
    "truth", "trick", "scam", "fraud", "warning", "danger",
]

EMOTION_WORDS = [
    "crazy", "insane", "shocking", "unbelievable", "terrifying", "scary", "dangerous", "devastating",
    "amazing", "incredible", "love", "hate", "fear", "afraid", "angry", "painful", "heartbreaking",
    "disaster", "crisis", "victim", "victims", "warning", "wild", "mind-blowing", "horrible",
]

CAUSAL_MARKERS = [
    "because", "so that", "which means", "that's why", "thats why", "this is why", "as a result",
    "the reason", "leads to", "causes", "therefore", "the result is", "so when",
]

FILLERS = ["um", "uh", "erm", "you know", "i mean", "sort of", "kind of", "basically", "literally", "right?"]

# Language-specific stopword / question-word additions. English base lists are
# always merged in; for languages without entries we fall back to English.
LANGUAGE_STOPWORDS = {
    "es": {"el", "la", "los", "las", "un", "una", "unos", "unas", "de", "en", "y", "o", "que", "es",
           "son", "se", "su", "sus", "con", "por", "para", "como", "mas", "pero", "este", "esta",
           "esto", "eso", "entonces", "muy", "sin", "sobre", "entre", "desde", "hasta", "hay",
           "ser", "est", "tener", "esta", "esos", "esas", "aquel", "aquel", "tambien", "tampoco"},
    "fr": {"le", "la", "les", "de", "des", "du", "d", "un", "une", "et", "ou", "que", "est",
           "sont", "se", "son", "ses", "il", "elle", "on", "dans", "pour", "avec", "plus",
           "mais", "ce", "cet", "cette", "il", "y", "au", "aux", "ne", "pas", "ni", "donc"},
    "de": {"der", "die", "das", "und", "in", "den", "von", "zu", "mit", "auf", "für",
           "ist", "sind", "nicht", "auch", "aber", "als", "es", "an", "aus", "am", "im",
           "so", "wie", "noch", "über", "bei", "nach", "vor", "keine", "ein", "eine", "einen"},
    "pt": {"o", "a", "os", "as", "de", "do", "da", "em", "e", "ou", "que", "é", "são",
           "se", "com", "para", "por", "um", "uma", "mas", "como", "mais", "não",
           "este", "esta", "isso", "muito", "sem", "entre", "até", "sobre", "como", "seu"},
    "it": {"il", "lo", "la", "i", "gli", "le", "di", "da", "in", "e", "o", "che", "non",
           "è", "sono", "un", "una", "di", "al", "del", "a", "il", "per", "con", "ma",
           "come", "se", "questo", "questa", "quello", "molto", "senza", "tra", "tra"},
    "nl": {"de", "het", "een", "en", "van", "in", "is", "niet", "dat", "op", "te",
            "de", "het", "dat", "dus", "maar", "als", "zijn", "met", "voor", "aan", "bij",
            "ook", "zo", "zoals", "meer", "minder", "geen", "een"},
    "ru": {"и", "в", "не", "что", "это", "это", "на", "для", "с", "по", "как", "но", "так",
           "же", "о", "из", "бы", "быть", "что", "какой", "какие", "такой", "этот", "эта",
           "только", "если", "да"},
}

LANGUAGE_QUESTION_WORDS = {
    "es": {"qué", "¿", "qué", "cuál", "cual", "quién", "quien", "cuándo", "cuando", "dónde", "donde", "por qué", "por que", "cómo", "como"},
    "fr": {"qui", "quoi", "où", "où", "comment", "comment", "pourquoi", "pourquoi", "quand", "quand", "est-ce", "est ce", "combien", "combien"},
    "de": {"was", "wie", "wann", "wo", "wer", "welche", "welche", "warum", "warum", "ob"},
    "pt": {"o que", "que", "qual", "quem", "quando", "onde", "como", "por que", "por que", "quanto", "quanto"},
    "it": {"che", "cui", "dove", "quando", "come", "perché", "perche", "quanto", "quanto", "cosa", "cosa"},
    "nl": {"wat", "hoe", "wanneer", "waar", "wie", "welke", "welke", "waarom", "waarom", "hoeveel", "hoeveel"},
    "ru": {"что", "как", "когда", "где", "кто", "какой", "какая", "почему", "почему", "сколько", "сколько"},
}


def effective_stopwords(language: str) -> set[str]:
    if language in LANGUAGE_STOPWORDS:
        return STOPWORDS | LANGUAGE_STOPWORDS[language]
    return STOPWORDS


def effective_question_words(language: str) -> set[str]:
    if language in LANGUAGE_QUESTION_WORDS:
        return QUESTION_WORDS | LANGUAGE_QUESTION_WORDS[language]
    return QUESTION_WORDS


NOISE_RE = re.compile(
    r"^[\[\(]?\s*(music|applause|laughter|silence|inaudible|blank_audio|cheering|footsteps|noise|"
    r"background noise|sound|sighs|laughs)\s*[\]\)]?$",
    re.I,
)

_NUMBER_RE = re.compile(
    r"\b\d[\d,.]*\s*(?:%|percent|million|billion|thousand|hundred|dollars?|shillings?|years?|months?|"
    r"weeks?|days?|hours?|people|times|x\b)?",
    re.I,
)

_TERMINAL_RE = re.compile(r"[.!?…][\"'”’)\]]*\s*$")
_WORD_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)


# --------------------------------------------------------------------------- #
# Text helpers
# --------------------------------------------------------------------------- #
def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _words(text: str) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(text)]


def _is_terminal(text: str) -> bool:
    return bool(_TERMINAL_RE.search(text.strip()))


def _is_noise(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    if NOISE_RE.match(t):
        return True
    if not _WORD_RE.search(t):
        return True
    return False


def _sentence_split(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?…])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


# --------------------------------------------------------------------------- #
# Building sentence units
# --------------------------------------------------------------------------- #
def build_units(segments: list[dict]) -> list[dict]:
    """Merge Whisper segments into sentence-like units with start/end times."""
    cleaned: list[dict] = []
    for seg in sorted(segments, key=lambda s: float(s.get("start", 0))):
        text = _norm(seg.get("text", ""))
        if _is_noise(text):
            continue
        try:
            start = max(0.0, float(seg.get("start", 0.0)))
            end = max(start + 0.2, float(seg.get("end", start + 0.2)))
        except (TypeError, ValueError):
            continue
        cleaned.append({"start": start, "end": end, "text": text})

    units: list[dict] = []
    cur: dict | None = None
    for seg in cleaned:
        if cur is None:
            cur = dict(seg)
        else:
            cur["text"] = cur["text"].rstrip() + " " + seg["text"].lstrip()
            cur["end"] = max(cur["end"], seg["end"])
        dur = cur["end"] - cur["start"]
        wc = len(_words(cur["text"]))
        if (_is_terminal(cur["text"]) and wc >= 4 and dur >= 1.5) or dur >= 16.0 or (_is_terminal(cur["text"]) and dur >= 6.0):
            units.append(cur)
            cur = None
    if cur is not None:
        if units and (cur["end"] - cur["start"]) < 2.5:
            units[-1]["text"] = units[-1]["text"].rstrip() + " " + cur["text"].lstrip()
            units[-1]["end"] = max(units[-1]["end"], cur["end"])
        else:
            units.append(cur)

    for i, u in enumerate(units):
        u["clean_start"] = (i == 0) or _is_terminal(units[i - 1]["text"])
        u["terminal"] = _is_terminal(u["text"])
    return units


# --------------------------------------------------------------------------- #
# Feature scoring
# --------------------------------------------------------------------------- #
def _top_keywords(words: list[str], limit: int = 5, stopwords: set[str] | None = None) -> list[tuple[str, int]]:
    sw = stopwords or STOPWORDS
    content = [w for w in words if len(w) > 3 and w not in sw and not w.isdigit() and not w.replace(",", "").isdigit()]
    return Counter(content).most_common(limit)


def _score_candidate(units: list[dict], i: int, j: int, start: float, end: float, video_duration: float, language: str = "en") -> dict:
    window_units = units[i:j + 1]
    text = " ".join(u["text"] for u in window_units).strip()
    words = _words(text)
    wc = len(words)
    dur = max(0.1, end - start)
    wps = wc / dur
    low = " " + text.lower() + " "
    first_text = window_units[0]["text"].strip()
    first_low = first_text.lower()
    stopwords = effective_stopwords(language)
    qwords = effective_question_words(language)

    # ---- Hook ------------------------------------------------------------
    hook = 0.0
    hook_notes: list[str] = []
    first_word_m = _WORD_RE.search(first_low)
    first_word = first_word_m.group(0) if first_word_m else ""
    if "?" in first_text:
        hook += 0.45
        hook_notes.append("question")
    if first_word in qwords:
        hook += 0.3
        hook_notes.append("question_word")
    hook_phrase_hit = next((p for p in HOOK_PHRASES if p in first_low), None)
    if hook_phrase_hit:
        hook += 0.35
        hook_notes.append("hook_phrase")
    if _NUMBER_RE.match(first_low):
        hook += 0.15
        hook_notes.append("number_start")
    if first_word in WEAK_STARTERS:
        hook -= 0.35
    if len(_words(first_text)) < 4:
        hook -= 0.3
    hook = max(0.0, min(1.0, hook))

    # ---- Insight / surprise ------------------------------------------------
    insight_hits = [p for p in INSIGHT_PHRASES if p in low]
    surprise_hits = [w for w in SURPRISE_WORDS if re.search(r"\b" + re.escape(w) + r"\b", low)]
    emotion_hits = [w for w in EMOTION_WORDS if re.search(r"\b" + re.escape(w) + r"\b", low)]
    number_matches = [m.group(0).strip() for m in _NUMBER_RE.finditer(text)]
    question_count = text.count("?")
    causal_hits = [p for p in CAUSAL_MARKERS if p in low]
    insight = min(
        1.0,
        0.16 * min(3, len(insight_hits))
        + 0.13 * min(3, len(surprise_hits))
        + 0.09 * min(3, len(number_matches))
        + 0.10 * min(2, len(emotion_hits))
        + 0.08 * min(3, question_count)
        + 0.08 * min(2, len(causal_hits)),
    )

    # ---- Completeness -----------------------------------------------------
    start_clean = bool(window_units[0].get("clean_start", True))
    end_terminal = bool(window_units[-1].get("terminal", _is_terminal(text)))
    completeness = (0.55 if end_terminal else 0.15) + (0.35 if start_clean else 0.10) + 0.10

    # ---- Density / filler --------------------------------------------------
    filler_count = sum(len(re.findall(r"\b" + re.escape(f) + r"\b", low)) for f in FILLERS)
    filler_ratio = filler_count / max(1, wc)
    density = math.exp(-((wps - 2.7) / 1.5) ** 2) * max(0.35, 1.0 - filler_ratio * 4.0)

    # ---- Cohesion ----------------------------------------------------------
    top_kw = _top_keywords(words, 5, stopwords)
    content_words = [w for w in words if len(w) > 3 and w not in stopwords]
    cohesion = min(1.0, sum(c for _, c in top_kw[:3]) / max(5.0, 0.12 * len(content_words)))

    # ---- Length preference -------------------------------------------------
    if 38.0 <= dur <= 56.0:
        length_score = 1.0
    elif 33.0 <= dur <= 58.5:
        length_score = 0.85
    else:
        length_score = 0.65

    total = (
        0.27 * hook
        + 0.25 * insight
        + 0.20 * completeness
        + 0.12 * density
        + 0.10 * cohesion
        + 0.06 * length_score
    )

    return {
        "i": i, "j": j, "start": start, "end": end, "duration": dur,
        "text": text, "words": wc, "wps": wps, "score": total,
        "hook": hook, "insight": insight, "completeness": completeness,
        "density": density, "cohesion": cohesion, "length_score": length_score,
        "hook_notes": hook_notes, "hook_phrase": hook_phrase_hit,
        "first_word": first_word, "first_text": first_text,
        "insight_hits": insight_hits, "surprise_hits": surprise_hits,
        "emotion_hits": emotion_hits, "number_matches": number_matches,
        "question_count": question_count, "causal_hits": causal_hits,
        "start_clean": start_clean, "end_terminal": end_terminal,
        "top_keywords": top_kw, "filler_ratio": filler_ratio,
        "keyword_set": {w for w, _ in top_kw},
        "mid": (start + end) / 2.0, "video_duration": video_duration,
    }


def _make_title(c: dict) -> str:
    kws = [w for w, cnt in c["top_keywords"] if cnt >= 2 and len(w) > 3]
    if len(kws) >= 2:
        return " & ".join(w.capitalize() for w in kws[:2])
    if len(kws) == 1:
        # try to find a second content word from the opening sentence
        for w in _words(c["first_text"]):
            if len(w) > 3 and w not in STOPWORDS and w != kws[0]:
                return f"{kws[0].capitalize()} & {w.capitalize()}"
        return kws[0].capitalize()
    words = _words(c["first_text"])[:6]
    return " ".join(w.capitalize() for w in words) if words else "Untitled clip"


def _make_hook(first_text: str, max_len: int = 160) -> str:
    text = _norm(first_text)
    if len(text) <= max_len:
        return text
    cut = text[:max_len].rsplit(" ", 1)[0].rstrip(",;: ")
    return cut + "…"


def _make_summary(units: list[dict], i: int, j: int, c: dict, max_len: int = 260) -> str:
    kws = {w for w, _ in c["top_keywords"]}
    candidate_units = units[i + 1:j + 1] or units[i:j + 1]
    scored: list[tuple[float, int, str]] = []
    for idx, u in enumerate(candidate_units):
        text = _norm(u["text"])
        if not text:
            continue
        uw = _words(text)
        if len(uw) < 3:
            continue
        score = sum(1.0 for w in uw if w in kws)
        score += 0.6 * len(set(_NUMBER_RE.findall(text)))
        score += 0.4 * sum(1 for f in ("the truth", "problem is", "which means", "because", "actually", "so ") if f in text.lower())
        scored.append((score, idx, text))
    if not scored:
        return _make_hook(c["text"], max_len)
    scored.sort(key=lambda t: (-t[0], t[1]))
    best = scored[0][2]
    if len(scored) > 1 and scored[1][1] != scored[0][1] and len(best) < max_len - 40:
        second = scored[1][2]
        if scored[1][0] >= scored[0][0] * 0.6 and len(best) + len(second) + 1 <= max_len:
            first_idx, second_idx = sorted([scored[0][1], scored[1][1]])
            pair = _norm(candidate_units[first_idx]["text"] + " " + candidate_units[second_idx]["text"])
            return pair if len(pair) <= max_len else pair[:max_len].rsplit(" ", 1)[0] + "…"
    if len(best) > max_len:
        best = best[:max_len].rsplit(" ", 1)[0].rstrip(",;: ") + "…"
    return best


def _make_why(c: dict) -> str:
    parts: list[str] = []
    if "question" in c["hook_notes"] or "question_word" in c["hook_notes"]:
        parts.append("Opens with a direct question that creates curiosity.")
    if c["hook_phrase"]:
        parts.append(f'Starts with a hook-style phrase ("{c["hook_phrase"]}").')
    if c["number_matches"]:
        examples = []
        for n in c["number_matches"]:
            n = n.strip()
            if n and n not in examples:
                examples.append(n)
            if len(examples) == 2:
                break
        parts.append("Uses concrete figures (" + ", ".join(examples) + ") for specificity and credibility.")
    if c["surprise_hits"]:
        words = list(dict.fromkeys(c["surprise_hits"]))[:3]
        parts.append("Contains surprising or contrarian language (" + ", ".join(words) + ").")
    if c["emotion_hits"]:
        words = list(dict.fromkeys(c["emotion_hits"]))[:2]
        parts.append("Has emotional language (" + ", ".join(words) + ") that can hold attention.")
    if c["causal_hits"]:
        parts.append("Explains cause and effect, so the point makes sense on its own.")
    if c["cohesion"] >= 0.55 and c["top_keywords"]:
        kws = [w for w, _ in c["top_keywords"][:2]]
        parts.append("Stays focused on one topic (" + ", ".join(kws) + ").")
    if c["start_clean"] and c["end_terminal"]:
        parts.append("Begins and ends on sentence boundaries, so the thought is complete.")
    elif c["end_terminal"]:
        parts.append("Ends on a complete sentence.")
    if not parts:
        parts.append("Complete thought with steady speech and no long pauses.")
    return " ".join(parts[:4])


def round_time(t: float) -> float:
    return round(max(0.0, t), 2)


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def suggest_clips(segments: list[dict], video_duration: float, count: int = 5, language: str = "en") -> dict:
    """Return up to ``count`` clip recommendations of 30-60 seconds each.

    ``language`` selects language-aware stopword / question-word lists used by
    the heuristics; it defaults to English.
    """
    if not language or language == "auto":
        language = "en"
    video_duration = float(video_duration)
    if not segments:
        return {"clips": [], "message": "No transcript segments are available."}
    if video_duration < config.MIN_CLIP_SECONDS:
        return {
            "clips": [],
            "message": f"The video is {video_duration:.1f}s long; a 30-60 second clip cannot fit.",
        }

    units = build_units(segments)
    if not units:
        return {"clips": [], "message": "No usable speech was found in the transcript."}

    candidates: list[dict] = []
    n = len(units)
    for i in range(n):
        for j in range(i, min(n, i + 16)):
            start = max(0.0, units[i]["start"])
            end = min(video_duration, units[j]["end"])
            dur = end - start
            if dur > config.MAX_CLIP_SECONDS + 0.01:
                break
            if dur < config.MIN_CLIP_SECONDS:
                continue
            if end <= start:
                continue
            candidates.append(_score_candidate(units, i, j, start, end, video_duration, language))

    if not candidates:
        return {
            "clips": [],
            "message": (
                "No complete 30-60 second sentence-bounded stretch was found in the transcript. "
                "The video may have too little speech or very long unpunctuated passages."
            ),
        }

    # Greedy diversity selection: highest score first, rejecting heavy overlap.
    selected: list[dict] = []
    remaining = sorted(candidates, key=lambda c: -c["score"])
    while len(selected) < count and remaining:
        best = None
        best_adj = -1.0
        for c in remaining:
            overlap = max((_overlap(c["start"], c["end"], s["start"], s["end"]) for s in selected), default=0.0)
            if overlap > 2.0:
                continue
            adj = c["score"]
            for s in selected:
                if abs(c["mid"] - s["mid"]) < 60.0:
                    adj *= 0.85
                    break
            # Avoid re-using a nearly identical keyword set
            shared = sum(1 for s in selected if c["keyword_set"] and s["keyword_set"]
                         and len(c["keyword_set"] & s["keyword_set"]) >= 4
                         and c["keyword_set"] != s["keyword_set"])
            if shared:
                adj *= 0.8
            if adj > best_adj:
                best_adj = adj
                best = c
        if best is None:
            break
        selected.append(best)
        remaining.remove(best)

    selected.sort(key=lambda c: c["start"])

    clips: list[dict] = []
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for idx, c in enumerate(selected, start=1):
        i, j = c["i"], c["j"]
        start = round_time(c["start"])
        end = round_time(c["end"])
        # Add a tiny safety pad so soft word onsets/endings are not clipped,
        # while staying inside 30-60 s and the video bounds.
        pad_start = 0.15 if start > 0 else 0.0
        pad_end = 0.20 if end < video_duration else 0.0
        if (end + pad_end) - (start - pad_start) <= config.MAX_CLIP_SECONDS:
            start = round_time(max(0.0, start - pad_start))
            end = round_time(min(video_duration, end + pad_end))
        duration = round(end - start, 2)

        excerpt = "\n".join(_norm(u["text"]) for u in units[i:j + 1])
        clip = {
            "id": idx,
            "number": idx,
            "start": start,
            "end": end,
            "duration": duration,
            "hook": _make_hook(c["first_text"]),
            "title": _make_title(c),
            "summary": _make_summary(units, i, j, c, max_len=260),
            "why": _make_why(c),
            "excerpt": excerpt,
            "word_count": c["words"],
            "score": round(c["score"] * 100, 1),
            "signals": {
                "hook": round(c["hook"], 2),
                "insight": round(c["insight"], 2),
                "completeness": round(c["completeness"], 2),
                "speech_rate_wps": round(c["wps"], 2),
                "topic_keywords": [w for w, _ in c["top_keywords"][:4]],
            },
            "status": "pending",
            "segment_range": {"first": i, "last": j},
            "created_at": now,
            "updated_at": now,
        }
        clips.append(clip)

    message = None
    if len(clips) < count:
        message = (
            f"Only {len(clips)} non-overlapping 30-60 second clip(s) could be suggested for this transcript."
        )
    return {"clips": clips, "message": message}


def excerpt_for_range(segments: list[dict], start: float, end: float) -> str:
    """Rebuild the transcript excerpt for a manually edited time range."""
    lines = []
    for seg in segments:
        try:
            s = float(seg.get("start", 0.0))
            e = float(seg.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        mid = (s + e) / 2.0
        if e > start + 0.02 and s < end - 0.02 and (s >= start - 0.3 or mid >= start):
            text = _norm(seg.get("text", ""))
            if text and not _is_noise(text):
                lines.append(text)
    if not lines:
        return "(No transcribed speech falls inside this time range.)"
    return "\n".join(lines)
