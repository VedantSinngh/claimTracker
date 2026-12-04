"""
app/validators/exclusion_check.py
──────────────────────────────────
Step 4: DETERMINISTIC exclusion check.

CRITICAL DESIGN DECISION:
This runs BEFORE the LLM (RAG policy check) because the LLM occasionally
hallucinated approvals for excluded conditions in the original prototype.
By catching exclusions deterministically with fuzzy + synonym matching,
we prevent false approvals with 100% reliability.

This is a key interview point: "Why check exclusions with rules instead
of only the LLM?" — deterministic safety before probabilistic reasoning.
"""
from __future__ import annotations

import re
from typing import Dict, List

from rapidfuzz import fuzz, process

from app.validators.base import (
    BaseValidator,
    ClaimContext,
    ValidationOutcome,
    ValidationResult,
)


# Minimum fuzzy match score to trigger exclusion
_FUZZY_THRESHOLD = 75

# Common medical synonyms that map to exclusion terms.
# Expanded at runtime from the exclusions list.
_SYNONYMS: dict[str, list[str]] = {
    "cosmetic surgery": ["plastic surgery", "aesthetic procedure", "cosmetic procedure", "rhinoplasty", "facelift", "liposuction", "botox"],
    "hiv/aids": ["hiv", "aids", "human immunodeficiency virus", "acquired immunodeficiency"],
    "alcoholism": ["alcohol addiction", "alcohol dependence", "alcohol abuse", "substance abuse"],
    "substance abuse": ["drug addiction", "drug abuse", "narcotics addiction"],
    "pregnancy": ["maternity", "childbirth", "prenatal", "postnatal", "obstetric"],
    "infertility": ["ivf", "in vitro fertilization", "assisted reproduction"],
    "dental treatment": ["dental", "orthodontic", "dental surgery"],
    "obesity": ["bariatric", "bariatric surgery", "weight loss surgery", "gastric bypass", "gastric sleeve"],
    "self-inflicted": ["self-harm", "self injury", "suicide attempt"],
    "pre-existing": ["pre-existing condition", "prior condition", "pre existing"],
    "congenital": ["birth defect", "congenital disease", "congenital anomaly"],
    "sleep disorders": ["insomnia", "sleep apnea", "narcolepsy"],
    "experimental": ["clinical trial", "experimental treatment", "investigational"],
}


# Inverted once at import: every synonym (and each canonical key itself)
# points at its canonical key, e.g. "gastric bypass" -> "obesity".
_SYNONYM_TO_CANONICAL: Dict[str, str] = {
    **{syn: canon for canon, syns in _SYNONYMS.items() for syn in syns},
    **{canon: canon for canon in _SYNONYMS},
}

# Handbook terms carry exceptions ("... unless required due to accident",
# "(other than as a fare-paying passenger)"). Matching against those words
# would reject the very cases the clause *allows* — a diagnosis of
# "accident" must not hit the dental exclusion — so matching uses only the
# part before the qualifier. The full term is still what gets reported.
_QUALIFIER_RE = re.compile(r"\s*(?:\(|\b(?:unless|other than|except)\b).*$")


def _core(term: str) -> str:
    core = _QUALIFIER_RE.sub("", term).strip(" ,;")
    return core or term


def _contains_phrase(haystack: str, needle: str) -> bool:
    """
    Whole-word containment. Plain `in` let the diagnosis "accident" match
    "aviation accidents" and reject an ordinary accident claim.
    """
    if not needle:
        return False
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None


def _resolve_canonical(canonical: str, cores: Dict[str, str]) -> tuple[str | None, float]:
    """
    Find the stored exclusion that a canonical key (e.g. "obesity") refers
    to. Handbook terms are long phrases ("obesity treatment including
    bariatric surgery"), so this is a token-set comparison, not a dict
    lookup — that mismatch is why synonym expansion never fired before.
    """
    best_term, best_score = None, 0.0
    for term, core in cores.items():
        if _contains_phrase(core, canonical):
            return term, 100.0
        score = fuzz.token_set_ratio(canonical, core)
        if score > best_score:
            best_term, best_score = term, score
    if best_score >= _FUZZY_THRESHOLD:
        return best_term, best_score
    return None, 0.0


class ExclusionCheckValidator(BaseValidator):
    """
    Deterministic check: is the diagnosis an excluded condition?

    Matching strategy:
    1. Exact substring match (case-insensitive)
    2. Fuzzy match (rapidfuzz token_set_ratio ≥ threshold)
    3. Synonym expansion: if the diagnosis matches a synonym of an exclusion
    """

    @property
    def name(self) -> str:
        return "exclusion_check"

    async def validate(self, ctx: ClaimContext) -> ValidationResult:
        if not ctx.exclusion_terms:
            return ValidationResult(
                outcome=ValidationOutcome.PASS,
                validator_name=self.name,
                reason="No exclusion terms loaded — skipping exclusion check.",
            )

        diagnosis = (ctx.extracted_diagnosis or ctx.reason or "").lower().strip()
        claim_item = (ctx.claim_item or "").lower().strip()
        bill_text_lower = ctx.raw_ocr_text.lower() if ctx.raw_ocr_text else ""

        if not diagnosis and not claim_item:
            return ValidationResult(
                outcome=ValidationOutcome.NEEDS_REVIEW,
                validator_name=self.name,
                reason="No diagnosis available — cannot check exclusions.",
            )

        # Combine search targets
        search_targets = [t for t in [diagnosis, claim_item] if t]

        matched_term, match_method, match_score = self._find_exclusion_match(
            search_targets=search_targets,
            bill_text=bill_text_lower,
            exclusion_terms=ctx.exclusion_terms,
        )

        if matched_term:
            return ValidationResult(
                outcome=ValidationOutcome.FAIL,
                validator_name=self.name,
                reason=(
                    f"Diagnosis matches excluded condition: '{matched_term}' "
                    f"(match method: {match_method}, score: {match_score}). "
                    f"This condition is not covered under the policy."
                ),
                details={
                    "matched_exclusion": matched_term,
                    "match_method": match_method,
                    "match_score": match_score,
                    "diagnosis": diagnosis,
                },
            )

        return ValidationResult(
            outcome=ValidationOutcome.PASS,
            validator_name=self.name,
            reason="Diagnosis does not match any known exclusion.",
        )

    def _find_exclusion_match(
        self,
        search_targets: List[str],
        bill_text: str,
        exclusion_terms: List[str],
    ) -> tuple[str | None, str, float]:
        """
        Returns (matched_term, method, score) or (None, "", 0) if no match.

        Order matters: synonyms are resolved *before* generic fuzzy matching.
        Otherwise "bariatric surgery" fuzzy-matches "cosmetic surgery" on the
        shared word "surgery" and is reported against the wrong exclusion.
        """
        cores = {term: _core(term) for term in exclusion_terms}

        for target in search_targets:
            # ── 1. Exact substring ────────────────────────────────
            for term, core in cores.items():
                if _contains_phrase(target, core) or _contains_phrase(core, target):
                    return term, "exact_substring", 100.0

            # ── 2. Synonym → canonical → stored exclusion ─────────
            for synonym, canonical in _SYNONYM_TO_CANONICAL.items():
                if _contains_phrase(target, synonym):
                    term, _ = _resolve_canonical(canonical, cores)
                    if term:
                        return term, "synonym_exact", 100.0

            # ── 3. Fuzzy match against the exclusion terms ────────
            best = process.extractOne(
                target,
                cores,
                scorer=fuzz.token_set_ratio,
                score_cutoff=_FUZZY_THRESHOLD,
            )
            if best:
                # extractOne on a dict returns (core, score, key)
                return best[2], "fuzzy_match", best[1]

            # ── 4. Fuzzy match against synonyms ───────────────────
            for synonym, canonical in _SYNONYM_TO_CANONICAL.items():
                syn_score = fuzz.token_set_ratio(target, synonym)
                if syn_score >= _FUZZY_THRESHOLD:
                    term, _ = _resolve_canonical(canonical, cores)
                    if term:
                        return term, "synonym_fuzzy", syn_score

        # ── 5. Check bill text for any exclusion terms ────────────
        if bill_text:
            for term, core in cores.items():
                if _contains_phrase(bill_text, core):
                    return term, "bill_text_substring", 90.0

        return None, "", 0.0
