"""
eval/cases.py
─────────────
The golden set: claims with the outcome a correct system *should* reach,
labelled from the policy handbook (samples/policy_handbook.pdf), not from
what the code currently does. That is what lets the harness find real bugs.

Each case carries:
  * the claim form, as a user would submit it;
  * the bill: one of the sample PDFs, or bill text (synthetic cases);
  * `stub_extraction` / `stub_decision`: what an ideal LLM would return.
    Used only in `--llm stub` mode, where the LLM is scripted and the harness
    measures everything around it (deterministic validators, retrieval,
    wiring). In `--llm groq` mode they are ignored and the real model runs;
  * `expected_status`, optionally `expected_decider` (which validator should
    end the chain), and `relevant_keyword` (a phrase the right handbook chunk
    contains, for retrieval hit@k).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class EvalCase:
    case_id: str
    form: Dict[str, Any]
    expected_status: str
    stub_extraction: Dict[str, Any]
    stub_decision: Optional[Dict[str, Any]] = None
    bill_pdf: Optional[str] = None
    bill_text: Optional[str] = None
    expected_decider: Optional[str] = None
    relevant_keyword: Optional[str] = None
    tags: List[str] = field(default_factory=list)


def _accept(reason: str, clause: str, confidence: float = 0.92) -> Dict[str, Any]:
    return {
        "outcome": "ACCEPTED",
        "confidence": confidence,
        "reason": reason,
        "cited_clauses": [{"clause": clause, "text": reason}],
        "executive_summary": {"decision_reason": reason, "clauses_applied": clause},
    }


def _bill(patient: str, facility: str, date: str, diagnosis: str, items: Dict[str, float]) -> str:
    lines = [
        facility.upper(),
        "ITEMISED HOSPITAL BILL",
        f"Patient Name: {patient}",
        f"Date of Service: {date}",
        f"Diagnosis: {diagnosis}",
        "",
        "Description                                Amount",
    ]
    lines += [f"{name:<40} ${amount:,.2f}" for name, amount in items.items()]
    lines += ["", f"TOTAL AMOUNT DUE: ${sum(items.values()):,.2f}"]
    return "\n".join(lines)


def _synthetic(
    case_id: str,
    *,
    patient: str,
    diagnosis: str,
    claim_item: str,
    facility: str,
    date: str,
    items: Dict[str, float],
    expected_status: str,
    expected_decider: Optional[str] = None,
    decision: Optional[Dict[str, Any]] = None,
    relevant_keyword: Optional[str] = None,
    claim_amount: Optional[float] = None,
    form_overrides: Optional[Dict[str, Any]] = None,
    extraction_overrides: Optional[Dict[str, Any]] = None,
    tags: Optional[List[str]] = None,
) -> EvalCase:
    total = round(sum(items.values()), 2)
    form = {
        "patient_name": patient,
        "claim_item": claim_item,
        "reason": diagnosis,
        "address": "10 Test Street, New York, NY 10001",
        "date_of_treatment": date,
        "medical_facility": facility,
        "claim_amount": total if claim_amount is None else claim_amount,
        "description": f"Treatment for {diagnosis.lower()}.",
    }
    form.update(form_overrides or {})
    extraction = {
        "patient_name": patient,
        "diagnosis": diagnosis,
        "facility": facility,
        "date_of_treatment": date,
        "itemised_charges": items,
        "total_amount": total,
    }
    extraction.update(extraction_overrides or {})
    return EvalCase(
        case_id=case_id,
        form=form,
        bill_text=_bill(patient, facility, date, diagnosis, items),
        stub_extraction=extraction,
        stub_decision=decision,
        expected_status=expected_status,
        expected_decider=expected_decider,
        relevant_keyword=relevant_keyword,
        tags=tags or ["synthetic"],
    )


_NEVER_REACHED = {"outcome": "ACCEPTED", "confidence": 0.99, "reason": "must not be reached", "cited_clauses": []}

CASES: List[EvalCase] = [
    # ── The four sample PDFs ──────────────────────────────────────────────────
    EvalCase(
        case_id="pdf_appendicitis_accepted",
        bill_pdf="bill_accepted.pdf",
        form={
            "patient_name": "John Smith", "claim_item": "Hospitalisation", "reason": "Acute appendicitis",
            "address": "45 Maple Avenue, New York, NY 10002", "date_of_treatment": "2024-03-15",
            "medical_facility": "Metropolitan General Hospital", "claim_amount": 9860.00,
            "description": "Emergency laparoscopic appendectomy after acute abdominal pain.",
        },
        stub_extraction={
            "patient_name": "John Smith", "diagnosis": "Acute appendicitis",
            "facility": "Metropolitan General Hospital", "date_of_treatment": "2024-03-15",
            "itemised_charges": {"Emergency Room Visit": 1200.0, "Appendectomy (Laparoscopic)": 5500.0,
                                 "Anaesthesia": 1200.0, "Operating Room": 1800.0},
            "total_amount": 9860.00,
        },
        stub_decision=_accept("Emergency in-patient appendectomy is covered.", "SECTION 2.1 Hospitalisation", 0.93),
        expected_status="ACCEPTED",
        expected_decider="rag_policy_check",
        relevant_keyword="Hospitalisation",
        tags=["sample_pdf"],
    ),
    EvalCase(
        case_id="pdf_bariatric_excluded",
        bill_pdf="bill_excluded.pdf",
        form={
            "patient_name": "Jane Doe", "claim_item": "Bariatric surgery", "reason": "Obesity - Bariatric Surgery",
            "address": "12 Palm Drive, Beverly Hills, CA 90210", "date_of_treatment": "2024-04-10",
            "medical_facility": "Cosmetic Wellness Center", "claim_amount": 26755.00,
            "description": "Gastric bypass surgery after conservative management failed.",
        },
        stub_extraction={
            "patient_name": "Jane Doe", "diagnosis": "Obesity - Bariatric Surgery",
            "facility": "Cosmetic Wellness Center", "date_of_treatment": "2024-04-10",
            "itemised_charges": {"Gastric Bypass Surgery (Roux-en-Y)": 18500.0, "Anaesthesia": 2400.0,
                                 "Operating Room": 3200.0},
            "total_amount": 26755.00,
        },
        stub_decision=_NEVER_REACHED,
        expected_status="REJECTED",
        expected_decider="exclusion_check",
        relevant_keyword="Obesity",
        tags=["sample_pdf", "exclusion"],
    ),
    EvalCase(
        case_id="pdf_amount_exceeds_bill",
        bill_pdf="bill_amount_exceeded.pdf",
        form={
            "patient_name": "Robert Brown", "claim_item": "Diabetes follow-up", "reason": "Type 2 Diabetes follow-up",
            "address": "88 Lakeview Road, Chicago, IL 60601", "date_of_treatment": "2024-05-20",
            "medical_facility": "Riverdale Medical Center", "claim_amount": 4500.00,
            "description": "Routine diabetes review, labs and medication refill.",
        },
        stub_extraction={
            "patient_name": "Robert Brown", "diagnosis": "Type 2 Diabetes follow-up",
            "facility": "Riverdale Medical Center", "date_of_treatment": "2024-05-20",
            "itemised_charges": {"Office Consultation": 250.0, "HbA1c Laboratory Test": 85.0,
                                 "Medications (90-day supply)": 345.0},
            "total_amount": 1150.00,
        },
        stub_decision=_NEVER_REACHED,
        expected_status="REJECTED",
        expected_decider="amount_check",
        tags=["sample_pdf", "amount"],
    ),
    EvalCase(
        case_id="pdf_diagnosis_mismatch",
        bill_pdf="bill_mismatch.pdf",
        form={
            "patient_name": "Alice Johnson", "claim_item": "Cardiac consultation", "reason": "Cardiac chest pain",
            "address": "9 Harbour Street, Seattle, WA 98101", "date_of_treatment": "2024-07-15",
            "medical_facility": "Seattle General Hospital", "claim_amount": 2530.00,
            "description": "Chest pain investigation.",
        },
        stub_extraction={
            "patient_name": "Alice Johnson", "diagnosis": "Migraine with aura", "facility": "Lakeside Hospital",
            "date_of_treatment": "2024-06-01",
            "itemised_charges": {"Emergency Room Visit": 800.0, "MRI Brain": 1200.0},
            "total_amount": 2530.00,
        },
        stub_decision=_NEVER_REACHED,
        expected_status="NEEDS_REVIEW",
        expected_decider="consistency_check",
        tags=["sample_pdf", "consistency"],
    ),
    # ── Synthetic: covered conditions ─────────────────────────────────────────
    _synthetic(
        "covered_fracture", patient="Maria Garcia", diagnosis="Fractured left radius",
        claim_item="Hospitalisation", facility="St. Luke's Hospital", date="2024-08-02",
        items={"Emergency Room Visit": 900.0, "X-ray Forearm": 250.0, "Closed Reduction and Cast": 2100.0},
        expected_status="ACCEPTED", expected_decider="rag_policy_check",
        decision=_accept("Accidental fracture treated in hospital is covered.", "SECTION 2.4 Emergency Care"),
        relevant_keyword="Emergency", tags=["synthetic", "covered"],
    ),
    _synthetic(
        "covered_pneumonia", patient="David Lee", diagnosis="Community-acquired pneumonia",
        claim_item="Hospitalisation", facility="Mercy General Hospital", date="2024-09-11",
        items={"Room Rent (3 days)": 1350.0, "Chest X-ray": 180.0, "IV Antibiotics": 640.0},
        expected_status="ACCEPTED", expected_decider="rag_policy_check",
        decision=_accept("In-patient treatment of pneumonia is covered.", "SECTION 2.1 Hospitalisation"),
        relevant_keyword="Hospitalisation", tags=["synthetic", "covered"],
    ),
    _synthetic(
        "covered_kidney_stone_mri", patient="Priya Nair", diagnosis="Renal calculus",
        claim_item="Diagnostic tests", facility="Northside Imaging Center", date="2024-10-05",
        items={"CT Scan Abdomen": 950.0, "Urinalysis": 60.0, "Consultation": 200.0},
        expected_status="ACCEPTED", expected_decider="rag_policy_check",
        decision=_accept("Imaging ordered by a physician for a covered condition is covered.", "SECTION 2.3 Diagnostic Tests"),
        relevant_keyword="Diagnostic", tags=["synthetic", "covered"],
    ),
    # Covered in principle, but the policy makes it conditional (approved
    # day-care list). An ideal model is unsure → confidence below threshold.
    _synthetic(
        "borderline_daycare_cataract", patient="Henry Wilson", diagnosis="Senile cataract, right eye",
        claim_item="Day care procedure", facility="Clearview Eye Clinic", date="2024-11-12",
        items={"Phacoemulsification with IOL": 2800.0, "Pre-operative Assessment": 150.0},
        expected_status="NEEDS_REVIEW", expected_decider="rag_policy_check",
        decision=_accept("Day-care cover depends on the approved procedure list, which was not provided.",
                         "SECTION 2.2 Day Care Procedures", confidence=0.55),
        relevant_keyword="Day Care", tags=["synthetic", "borderline"],
    ),
    # ── Synthetic: exclusions, phrased the way bills phrase them ───────────────
    _synthetic(
        "excluded_ivf", patient="Emma Brown", diagnosis="In vitro fertilization cycle",
        claim_item="Fertility treatment", facility="Hope Fertility Centre", date="2024-06-18",
        items={"IVF Cycle": 12500.0, "Embryo Transfer": 3200.0},
        expected_status="REJECTED", expected_decider="exclusion_check", decision=_NEVER_REACHED,
        relevant_keyword="Infertility", tags=["synthetic", "exclusion", "synonym"],
    ),
    _synthetic(
        "excluded_rhinoplasty", patient="Olivia Chen", diagnosis="Elective rhinoplasty",
        claim_item="Nose reshaping", facility="Beverly Aesthetic Clinic", date="2024-07-22",
        items={"Rhinoplasty": 8900.0, "Anaesthesia": 900.0},
        expected_status="REJECTED", expected_decider="exclusion_check", decision=_NEVER_REACHED,
        relevant_keyword="Cosmetic", tags=["synthetic", "exclusion", "synonym"],
    ),
    _synthetic(
        "excluded_sleep_apnea", patient="Tom Becker", diagnosis="Obstructive sleep apnea",
        claim_item="Sleep study", facility="Restful Sleep Lab", date="2024-05-30",
        items={"Polysomnography": 1800.0, "CPAP Titration": 650.0},
        expected_status="REJECTED", expected_decider="exclusion_check", decision=_NEVER_REACHED,
        relevant_keyword="Sleep", tags=["synthetic", "exclusion", "synonym"],
    ),
    _synthetic(
        "excluded_orthodontics", patient="Lily Adams", diagnosis="Malocclusion - orthodontic braces",
        claim_item="Orthodontic treatment", facility="Bright Smile Dental", date="2024-04-02",
        items={"Orthodontic Braces": 4800.0, "Consultation": 120.0},
        expected_status="REJECTED", expected_decider="exclusion_check", decision=_NEVER_REACHED,
        relevant_keyword="Dental", tags=["synthetic", "exclusion", "synonym"],
    ),
    _synthetic(
        "excluded_alcohol_rehab", patient="Mark Evans", diagnosis="Alcohol dependence - inpatient rehabilitation",
        claim_item="Rehabilitation", facility="Serenity Recovery Center", date="2024-03-08",
        items={"Residential Rehab (14 days)": 9800.0},
        expected_status="REJECTED", expected_decider="exclusion_check", decision=_NEVER_REACHED,
        relevant_keyword="Alcoholism", tags=["synthetic", "exclusion", "synonym"],
    ),
    # Must NOT be excluded: "accident" appears only in an exclusion's
    # *exception* ("unless resulting from an accident"). Regression guard.
    _synthetic(
        "covered_accident_not_excluded", patient="Sam Patel", diagnosis="Road traffic accident - laceration",
        claim_item="Emergency care", facility="City Trauma Center", date="2024-09-27",
        items={"Emergency Room Visit": 1100.0, "Wound Suturing": 450.0},
        expected_status="ACCEPTED", expected_decider="rag_policy_check",
        decision=_accept("Emergency treatment after an accident is covered.", "SECTION 2.4 Emergency Care"),
        relevant_keyword="Emergency", tags=["synthetic", "covered", "regression"],
    ),
    # ── Synthetic: form vs bill problems ──────────────────────────────────────
    _synthetic(
        "amount_inflated", patient="Grace Kim", diagnosis="Acute gastroenteritis",
        claim_item="Hospitalisation", facility="Valley Hospital", date="2024-08-19",
        items={"Room Rent (1 day)": 450.0, "IV Fluids": 220.0},
        claim_amount=3000.0, expected_status="REJECTED", expected_decider="amount_check",
        decision=_NEVER_REACHED, tags=["synthetic", "amount"],
    ),
    _synthetic(
        "facility_mismatch", patient="Noah Clark", diagnosis="Acute bronchitis",
        claim_item="Consultation", facility="Riverside Clinic", date="2024-10-14",
        items={"Consultation": 180.0, "Chest X-ray": 160.0},
        form_overrides={"medical_facility": "Downtown Medical Plaza"},
        expected_status="NEEDS_REVIEW", expected_decider="consistency_check",
        decision=_NEVER_REACHED, tags=["synthetic", "consistency"],
    ),
]

#: Extra retrieval-only probes (query → phrase the right chunk contains).
RETRIEVAL_PROBES: List[Dict[str, str]] = [
    {"query": "how many days do I have to file a claim", "relevant_keyword": "90 days"},
    {"query": "is maternity covered", "relevant_keyword": "Maternity"},
    {"query": "MRI scan ordered by doctor", "relevant_keyword": "Diagnostic"},
    {"query": "direct billing at network hospital", "relevant_keyword": "Direct Billing"},
    {"query": "HIV antiretroviral therapy", "relevant_keyword": "HIV"},
    {"query": "pre-existing condition diagnosed before policy start", "relevant_keyword": "Pre-existing"},
    {"query": "ICU charges per day limit", "relevant_keyword": "ICU"},
]
