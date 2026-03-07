from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional


@dataclass
class LatexProfile:
    needs_latex: bool
    confidence: float
    detected_signals: List[str] = field(default_factory=list)
    raw_text: str = ""
    latex_text: Optional[str] = None
    normalisation_status: str = "pending"  # pending | done | failed | not_needed


_SUBJECT_PRIOR = {
    "physics": 0.4,
    "chemistry": 0.4,
    "mathematics": 0.4,
    "maths": 0.4,
    "biology": 0.2,
}

_GREEK_OR_MATH_SIGNAL_PATTERNS = {
    "greek_letter_alpha_beta_gamma_delta": re.compile(r"[αβγδ]"),
    "unicode_minus": re.compile(r"[−]"),
    "times_symbol": re.compile(r"[×]"),
    "ohm_symbol": re.compile(r"[Ω]"),
    "degree_symbol": re.compile(r"[°]"),
    "delta_symbol": re.compile(r"[∆]"),
}


def detect_latex_need(
    text: str,
    subject: Optional[str],
    images_present: bool,
    tables_present: bool,
) -> LatexProfile:
    raw = text or ""
    s = (subject or "").strip().lower()
    confidence = 0.0
    signals: List[str] = []

    # 1) Subject prior.
    prior = _SUBJECT_PRIOR.get(s, 0.0)
    if prior > 0:
        confidence += prior
        signals.append(f"subject_prior:{s}")

    # 2) Unicode math/Greek symbols (+0.25 each type, capped +0.3 total).
    symbol_bonus = 0.0
    for label, pat in _GREEK_OR_MATH_SIGNAL_PATTERNS.items():
        if pat.search(raw):
            signals.append(f"unicode_signal:{label}")
            symbol_bonus += 0.25
    if symbol_bonus > 0:
        symbol_bonus = min(symbol_bonus, 0.3)
        confidence += symbol_bonus

    # 3) Suspicious digit-letter adjacency.
    if re.search(r"[A-Za-z]\d+[A-Za-z]?", raw):
        confidence += 0.2
        signals.append("digit_letter_adjacency")

    # 4) Known equation fragments.
    equation_fragment_detected = False
    if "= " in raw:
        equation_fragment_detected = True
        signals.append("equation_equals_fragment")
    if re.search(r"\d+/\d+", raw):
        equation_fragment_detected = True
        signals.append("slash_fraction_fragment")
    if re.search(r"\bdelta\b", raw, flags=re.IGNORECASE):
        equation_fragment_detected = True
        signals.append("delta_word_fragment")
    if "∆" in raw:
        equation_fragment_detected = True
        signals.append("delta_symbol_fragment")
    if equation_fragment_detected:
        confidence += 0.1

    # 5) Images/tables alongside question.
    if images_present or tables_present:
        confidence += 0.1
        signals.append("media_present_with_question")

    confidence = min(confidence, 1.0)
    needs_latex = confidence >= 0.35
    status = "pending" if needs_latex else "not_needed"

    return LatexProfile(
        needs_latex=needs_latex,
        confidence=round(confidence, 3),
        detected_signals=signals,
        raw_text=raw,
        latex_text=None,
        normalisation_status=status,
    )


def split_representations(text: str, latex_text: str) -> dict:
    return {"raw": text, "latex": latex_text}


def classify_mcq_option_latex_need(option_text: str) -> bool:
    t = option_text or ""
    has_number_with_unit = bool(
        re.search(
            r"\b\d+(?:\.\d+)?\s*(?:"
            r"m|cm|mm|km|s|ms|kg|g|N|J|W|V|A|Ω|ohm|Hz|Pa|mol|K|°C|eV|rad"
            r")\b",
            t,
            flags=re.IGNORECASE,
        )
    )
    has_formula_pattern = bool(
        re.search(
            r"(?:[A-Za-z]\s*=\s*[A-Za-z0-9])|"
            r"(?:\b[A-Z][a-z]?\d+\b)|"
            r"(?:\d+/\d+)|"
            r"(?:\b\d+(?:\.\d+)?\s*[x×]\s*10\s*[\-−]?\d+\b)",
            t,
        )
    )
    has_math_operator = bool(re.search(r"[=+\-−×*/^<>]", t))
    return has_number_with_unit or has_formula_pattern or has_math_operator


def _normalise_via_llm(text: str, system_prompt: str) -> str:
    raise NotImplementedError("LLM normalisation is intentionally left as a placeholder.")


def normalise(profile: LatexProfile, llm_caller: Callable) -> LatexProfile:
    if not profile.needs_latex:
        profile.normalisation_status = "not_needed"
        return profile

    system_prompt = (
        "Normalise the input text into LaTeX while preserving meaning and prose. "
        "Return only the LaTeX-normalised text."
    )
    try:
        _ = llm_caller
        latex_out = _normalise_via_llm(profile.raw_text, system_prompt)
        profile.latex_text = latex_out
        profile.normalisation_status = "done"
    except Exception:
        profile.normalisation_status = "failed"
    return profile
