"""
Screening rules used by the patient app (rx_08_patient_app.py).
Pure Python, no web dependencies. Every flag carries the evidence text it came from.

These rules SCREEN for issues a prescriber should review. They do not decide whether a person
should take a medicine and they do not calculate doses.
"""
import math
import re

# Small curated table for the 20 starter drugs (extend it as you add drugs; have a pharmacist review).
CLASSES = {
    "warfarin":      {"class": "anticoagulant", "allergy_terms": ["warfarin", "coumarin"]},
    "clopidogrel":   {"class": "antiplatelet", "allergy_terms": ["clopidogrel", "thienopyridine"]},
    "aspirin":       {"class": "NSAID", "allergy_terms": ["aspirin", "salicylate", "salicylates", "nsaid", "nsaids"]},
    "ibuprofen":     {"class": "NSAID", "allergy_terms": ["ibuprofen", "nsaid", "nsaids", "aspirin"]},
    "codeine":       {"class": "opioid", "allergy_terms": ["codeine", "opioid", "opiate", "opioids"]},
    "tramadol":      {"class": "opioid", "allergy_terms": ["tramadol", "opioid", "opiate", "opioids"]},
    "carbamazepine": {"class": "anticonvulsant", "allergy_terms": ["carbamazepine", "tricyclic"]},
    "simvastatin":   {"class": "statin", "allergy_terms": ["simvastatin", "statin", "statins"]},
    "atorvastatin":  {"class": "statin", "allergy_terms": ["atorvastatin", "statin", "statins"]},
    "metformin":     {"class": "biguanide", "allergy_terms": ["metformin", "biguanide"]},
    "amlodipine":    {"class": "calcium channel blocker", "allergy_terms": ["amlodipine", "dihydropyridine"]},
    "lisinopril":    {"class": "ACE inhibitor", "allergy_terms": ["lisinopril", "ace inhibitor", "ace inhibitors"]},
    "omeprazole":    {"class": "proton pump inhibitor", "allergy_terms": ["omeprazole", "ppi", "proton pump inhibitor"]},
    "fluoxetine":    {"class": "SSRI", "allergy_terms": ["fluoxetine", "ssri", "ssris"]},
    "sertraline":    {"class": "SSRI", "allergy_terms": ["sertraline", "ssri", "ssris"]},
    "allopurinol":   {"class": "xanthine oxidase inhibitor", "allergy_terms": ["allopurinol"]},
    "azathioprine":  {"class": "immunosuppressant", "allergy_terms": ["azathioprine", "thiopurine"]},
    "tamoxifen":     {"class": "SERM", "allergy_terms": ["tamoxifen"]},
    "amoxicillin":   {"class": "penicillin antibiotic", "allergy_terms": ["amoxicillin", "penicillin", "penicillins", "beta-lactam", "beta lactam", "cephalosporin"]},
    "levothyroxine": {"class": "thyroid hormone", "allergy_terms": ["levothyroxine"]},
}

# Words that identify a drug (or its class) inside another drug's interaction text.
INTERACTION_TERMS = {
    "warfarin": ["warfarin", "anticoagulant", "anticoagulants", "coumarin"],
    "clopidogrel": ["clopidogrel", "antiplatelet"],
    "aspirin": ["aspirin", "nsaid", "nsaids", "salicylate", "salicylates"],
    "ibuprofen": ["ibuprofen", "nsaid", "nsaids"],
    "codeine": ["codeine", "opioid", "opioids"],
    "tramadol": ["tramadol", "opioid", "opioids"],
    "simvastatin": ["simvastatin", "statin", "statins"],
    "atorvastatin": ["atorvastatin", "statin", "statins"],
    "lisinopril": ["lisinopril", "ace inhibitor", "ace inhibitors"],
    "omeprazole": ["omeprazole", "proton pump inhibitor", "proton pump inhibitors"],
    "fluoxetine": ["fluoxetine", "ssri", "ssris", "selective serotonin reuptake inhibitor",
                   "selective serotonin reuptake inhibitors"],
    "sertraline": ["sertraline", "ssri", "ssris", "selective serotonin reuptake inhibitor",
                   "selective serotonin reuptake inhibitors"],
    "amoxicillin": ["amoxicillin", "penicillin", "penicillins"],
}

SEV_ORDER = {"High": 0, "Moderate": 1, "Info": 2}


def egfr_ckd_epi_2021(scr_mg_dl, age, sex):
    """eGFR in mL/min/1.73 m2 (CKD-EPI 2021, race-free). sex: 'Female' or 'Male'."""
    if not scr_mg_dl or scr_mg_dl <= 0 or not age:
        return None
    female = sex == "Female"
    kappa = 0.7 if female else 0.9
    alpha = -0.241 if female else -0.302
    ratio = scr_mg_dl / kappa
    egfr = 142 * (min(ratio, 1) ** alpha) * (max(ratio, 1) ** -1.200) * (0.9938 ** age)
    return egfr * (1.012 if female else 1.0)


def excerpt(text, pattern, n=2, width=280):
    """Up to n sentences from text matching the regex pattern, trimmed."""
    if not text:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    hits = [s.strip() for s in sentences if re.search(pattern, s, flags=re.I)]
    return " ... ".join(h[:width] for h in hits[:n])


def build_flags(profile, drug, label, dosing, cpic_rows, selected):
    """
    profile : dict(age, sex, pregnant, breastfeeding, egfr, liver_disease, allergies[list], genes{gene: result})
    label   : dict with boxed_warning, contraindications, warnings, drug_interactions
    dosing  : dict (may be empty) with dosage_and_administration, geriatric_use, ...
    cpic_rows: list of (gene, level)
    selected: all drugs in the review (current + candidate)
    """
    flags = []

    def add(sev, title, detail=""):
        flags.append({"severity": sev, "title": title, "detail": detail})

    label = label or {}
    dosing = dosing or {}
    boxed = label.get("boxed_warning") or ""
    contra = (boxed + " " + (label.get("contraindications") or ""))
    warn = label.get("warnings") or ""
    inter = label.get("drug_interactions") or ""
    dose_text = dosing.get("dosage_and_administration") or ""
    info = CLASSES.get(drug, {})

    # 1. Allergy
    terms = {drug} | set(info.get("allergy_terms", []))
    for a in profile.get("allergies", []):
        if not a:
            continue
        if any(a in t or t in a for t in terms):
            add("High", f"Reported allergy '{a}' may conflict with {drug}",
                "Matches the drug name or its class. Confirm the allergy history with the prescriber.")
        elif len(a) >= 4 and a in contra.lower():
            add("Moderate", f"Allergy term '{a}' appears in the {drug} label contraindications",
                excerpt(contra, re.escape(a)))

    # 2. Age
    age = profile.get("age")
    if age is not None and age < 18:
        ex = excerpt(contra, r"pediatric|paediatric|children|younger than 1[28]|under (the age of )?1[28]")
        if ex:
            add("High", "Patient is under 18 and the label has age-related contraindication text", ex)
        else:
            add("Info", "Patient is under 18: check the pediatric use section of the label")
    if age is not None and age >= 65 and dosing.get("geriatric_use"):
        add("Info", "Patient is 65 or older: review the geriatric use section of the label",
            dosing["geriatric_use"][:400])

    # 3. Pregnancy / breastfeeding
    if profile.get("pregnant"):
        ex = excerpt(contra, r"pregnan")
        if ex:
            add("High", "Pregnancy: label contraindication or boxed warning mentions pregnancy", ex)
        else:
            add("Info", "Pregnancy: review the pregnancy section of the label",
                (dosing.get("pregnancy") or "")[:400])
    if profile.get("breastfeeding"):
        ex = excerpt(contra + " " + warn, r"nursing|breast")
        add("Moderate" if ex else "Info", "Breastfeeding: review lactation information on the label", ex)

    # 4. Kidney function
    egfr = profile.get("egfr")
    if egfr is not None and egfr < 60:
        ex = excerpt(contra + " " + warn + " " + dose_text, r"renal|kidney|creatinine clearance")
        sev = "High" if (egfr < 30 and ex) else ("Moderate" if ex else "Info")
        add(sev, f"Reduced kidney function (eGFR about {egfr:.0f})",
            ex or "No kidney-related text found in the saved label sections.")

    # 5. Liver
    if profile.get("liver_disease"):
        ex = excerpt(contra + " " + warn + " " + dose_text, r"hepatic|liver")
        add("Moderate" if ex else "Info", "Liver disease reported", ex or "No liver-related text found in the saved label sections.")

    # 6. Genetics (CPIC)
    genes = profile.get("genes", {})
    for gene, level in cpic_rows:
        res = genes.get(gene)
        if res == "Variant / abnormal result":
            sev = {"A": "High", "B": "Moderate"}.get(level, "Info")
            add(sev, f"{gene} variant reported (CPIC level {level} gene-drug pair)",
                "A CPIC guideline exists for this gene and drug. Ask the prescriber to review dosing or alternatives.")
        elif res is None and level == "A":
            add("Info", f"{gene} result not provided (CPIC level A pair)",
                "Genotype testing for this gene could change prescribing for this drug.")

    # 7. Interactions and duplicate classes
    for other in selected:
        if other == drug:
            continue
        terms_o = INTERACTION_TERMS.get(other, [other])
        pat = r"\b(" + "|".join(re.escape(t) for t in terms_o) + r")\b"
        if re.search(pat, inter, flags=re.I):
            add("Moderate", f"The {drug} label mentions {other} (or its drug class) in its interaction section",
                excerpt(inter, pat))
        c1, c2 = info.get("class"), CLASSES.get(other, {}).get("class")
        if c1 and c1 == c2:
            add("Moderate", f"{drug} and {other} are both {c1} drugs", "Therapeutic duplication should be reviewed.")

    # 8. Boxed warning
    if boxed:
        add("Info", "The label has a boxed warning", boxed[:500])

    flags.sort(key=lambda f: SEV_ORDER[f["severity"]])
    return flags


# ---------------------------------------------------------------------------
# Traffic-light verdict and shareable report
# ---------------------------------------------------------------------------
VERDICT_TEXT = {
    "red": ("Don't take this yet",
            "We found a high-priority issue. Speak to a pharmacist or doctor before taking it."),
    "amber": ("Check with your pharmacist before taking",
              "We found items that are worth a quick professional check."),
    "green": ("No problems found in our checks",
              "This is not a guarantee of safety. Follow your prescription and ask a pharmacist if unsure."),
}
_RANK = {"green": 0, "amber": 1, "red": 2}


def verdict(flags):
    """'red' if any High flag, 'amber' if any Moderate flag, otherwise 'green' (never 'safe')."""
    sev = {f["severity"] for f in flags}
    if "High" in sev:
        return "red"
    if "Moderate" in sev:
        return "amber"
    return "green"


def worst(verdicts):
    return max(verdicts, key=lambda v: _RANK[v]) if verdicts else "green"


def make_report(profile, results, selected, candidate, generated_on=None):
    """Plain-text report a customer can hand to a pharmacist or doctor. results: {drug: [flags]}."""
    import datetime
    when = generated_on or datetime.date.today().isoformat()
    L = ["PRECISIONRX MEDICATION SAFETY CHECK (PROTOTYPE)", f"Generated: {when}", ""]
    L.append("PATIENT SUMMARY")
    L.append(f"- Age: {profile.get('age')}   Sex: {profile.get('sex')}")
    if profile.get("egfr") is not None:
        L.append(f"- Estimated kidney function: eGFR about {profile['egfr']:.0f} mL/min/1.73 m2 (CKD-EPI 2021)")
    if profile.get("pregnant"):
        L.append("- Pregnant")
    if profile.get("breastfeeding"):
        L.append("- Breastfeeding")
    if profile.get("liver_disease"):
        L.append("- Known liver disease")
    L.append("- Allergies: " + (", ".join(profile.get("allergies", [])) or "none reported"))
    genes = profile.get("genes", {})
    L.append("- Genetic results: " + (", ".join(f"{g}: {r}" for g, r in genes.items()) or "none provided"))
    L.append("")
    L.append("MEDICINES REVIEWED")
    for d in selected:
        L.append(f"- {d}" + (" (being considered)" if d == candidate else " (current)"))
    L.append("")
    overall = worst([verdict(f) for f in results.values()])
    L.append("OVERALL RESULT: " + VERDICT_TEXT[overall][0].upper())
    L.append(VERDICT_TEXT[overall][1])
    for d in selected:
        flags = results[d]
        v = verdict(flags)
        L += ["", "-" * 60, f"{d.upper()}: {VERDICT_TEXT[v][0]}"]
        if not flags:
            L.append("  No items found in the saved data.")
        for f in flags:
            L.append(f"  [{f['severity'].upper()}] {f['title']}")
            if f["detail"]:
                L.append(f"      Evidence: {f['detail']}")
    L += ["", "-" * 60,
          "Sources: FDA drug labels, FDA adverse event reports (FAERS), CPIC pharmacogenomic guidelines.",
          "This report is a screening aid for a pharmacist or doctor. It is not a diagnosis or a prescription "
          "and it does not calculate doses. Do not start, stop or change a medicine because of this report alone."]
    return "\n".join(L)
