"""
STEP 9 - Customer app: patient details -> traffic-light safety check -> report for a pharmacist.
Run:   python -m streamlit run rx_09_customer_app.py
Leave the terminal open while the app is running (that is normal). Stop with Ctrl + C.
"""
import csv
import datetime
import os
import sqlite3
import sys

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
from rx_body import (LEVEL_NAME, ORGANS, body_html, level_from_count,  # noqa: E402
                     patient_concerns, summarize)
from rx_llm import explain  # noqa: E402
from rx_flags import (VERDICT_TEXT, build_flags, egfr_ckd_epi_2021,  # noqa: E402
                      make_report, verdict, worst)

DB = os.path.join(BASE, "rx_database.db")
DATA = os.path.join(BASE, "rx_data")
st.set_page_config(page_title="PrecisionRx", layout="wide")

if not os.path.exists(DB):
    st.error("Database not found. Run step 2 first: python rx_02_make_database.py")
    st.stop()
con = sqlite3.connect(DB)


def has_table(name):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def row_dict(sql, params=()):
    cur = con.execute(sql, params)
    r = cur.fetchone()
    return dict(zip([c[0] for c in cur.description], r)) if r else {}


NOISE = ["DRUG INEFFECTIVE", "OFF LABEL USE", "PRODUCT USE IN UNAPPROVED INDICATION",
         "INTENTIONAL PRODUCT USE ISSUE", "PRODUCT DOSE OMISSION ISSUE",
         "INCORRECT DOSE ADMINISTERED", "DRUG INTERACTION", "DEATH",
         "CONDITION AGGRAVATED", "THERAPEUTIC PRODUCT EFFECT INCOMPLETE"]
GENES = ["CYP2C19", "CYP2D6", "CYP2C9", "VKORC1", "HLA-B", "SLCO1B1", "TPMT"]
GENE_OPTS = ["Not tested", "Normal result", "Variant / abnormal result"]
drugs = [r[0] for r in con.execute("SELECT drug FROM drugs_rxnorm ORDER BY drug")]

V = "Variant / abnormal result"
DEMO = {
    "(none)": None,
    "Elderly woman, weak kidneys, CYP2C19 variant: clopidogrel + codeine": dict(
        age=70, sex="Female", creat=2.0, allergies="", genes={"CYP2C19": V},
        current=["clopidogrel"], candidate="codeine"),
    "Pregnant woman, warfarin being considered": dict(
        age=28, sex="Female", preg=True, current=[], candidate="warfarin"),
    "Penicillin allergy, amoxicillin being considered": dict(
        age=35, sex="Male", allergies="penicillin", current=[], candidate="amoxicillin"),
    "8-year-old child, codeine being considered": dict(
        age=8, sex="Male", current=[], candidate="codeine"),
    "Two antidepressants of the same class": dict(
        age=40, sex="Female", current=["fluoxetine"], candidate="sertraline"),
}

# ---- widget defaults (kept in session_state so demo cases can fill the form) ----
DEFAULTS = {"k_age": 45, "k_sex": "Female", "k_creat": 0.0, "k_preg": False, "k_bf": False,
            "k_liver": False, "k_allergies": "", "k_current": [], "k_candidate": "None"}
DEFAULTS.update({"g_" + g: GENE_OPTS[0] for g in GENES})
for k, v in DEFAULTS.items():
    st.session_state.setdefault(k, v)


def apply_case():
    case = DEMO.get(st.session_state.get("demo_case"))
    if not case:
        return
    st.session_state.update(DEFAULTS)
    st.session_state.update({
        "k_age": case.get("age", 45), "k_sex": case.get("sex", "Female"),
        "k_creat": case.get("creat", 0.0), "k_preg": case.get("preg", False),
        "k_allergies": case.get("allergies", ""),
        "k_current": [d for d in case.get("current", []) if d in drugs],
        "k_candidate": case.get("candidate") if case.get("candidate") in drugs else "None",
    })
    for g, r in case.get("genes", {}).items():
        st.session_state["g_" + g] = r
    st.session_state.pop("review", None)


# ---- sidebar: demo cases + evidence of quality ----
sb = st.sidebar
sb.header("Try a demo case")
sb.selectbox("Load an example", list(DEMO.keys()), key="demo_case", on_change=apply_case)
if has_table("validation_results"):
    vr = pd.read_sql_query("SELECT test_type, result FROM validation_results", con)

    def frac(t, ok):
        sub = vr[vr.test_type == t]
        return f"{(sub.result == ok).sum()} / {len(sub)}" if len(sub) else "n/a"

    sb.header("Validation")
    sb.metric("Known side effects detected", frac("adr_positive", "detected"))
    sb.metric("Negative controls clean", frac("adr_negative", "clean"))
    sb.metric("Known gene-drug pairs in CPIC", frac("cpic", "found"))
hist_path = os.path.join(DATA, "validation_history.csv")
if os.path.exists(hist_path):
    h = pd.read_csv(hist_path)
    if len(h) >= 2:
        h["Known side effects detected %"] = 100 * h["detected"] / h["positives"]
        sb.header("Accuracy over time")
        sb.line_chart(h.set_index("date")[["Known side effects detected %"]])

# ---- main page ----
st.title("PrecisionRx - medication safety check (prototype)")
st.warning(
    "A screening aid, not medical advice. It checks a profile against FDA labels, adverse-event reports and "
    "CPIC guidelines. It never says a medicine is safe and does not calculate doses. Do not start, stop or "
    "change a medicine because of this result alone."
)

with st.form("patient"):
    st.subheader("1. About the patient")
    c1, c2, c3 = st.columns(3)
    c1.number_input("Age (years)", min_value=0, max_value=120, key="k_age")
    c2.selectbox("Sex", ["Female", "Male"], key="k_sex")
    c3.number_input("Serum creatinine (mg/dL), 0 = not available", min_value=0.0, max_value=15.0,
                    step=0.1, key="k_creat")
    c4, c5, c6 = st.columns(3)
    c4.checkbox("Pregnant (if applicable)", key="k_preg")
    c5.checkbox("Breastfeeding (if applicable)", key="k_bf")
    c6.checkbox("Known liver disease", key="k_liver")
    st.text_input("Allergies (comma separated, e.g. penicillin, aspirin)", key="k_allergies")

    st.subheader("2. Genetic test results (optional)")
    gcols = st.columns(len(GENES))
    for i, g in enumerate(GENES):
        gcols[i].selectbox(g, GENE_OPTS, key="g_" + g)

    st.subheader("3. Medicines")
    st.multiselect("Medicines the patient already takes", drugs, key="k_current")
    st.selectbox("Medicine being considered (optional)", ["None"] + drugs, key="k_candidate")
    go = st.form_submit_button("Run safety check")

if go:
    s = st.session_state
    sex = s["k_sex"]
    current, candidate = list(s["k_current"]), s["k_candidate"]
    selected = list(current)
    if candidate != "None" and candidate not in selected:
        selected.append(candidate)
    if not selected:
        st.error("Choose at least one medicine.")
    else:
        egfr = egfr_ckd_epi_2021(s["k_creat"], s["k_age"], sex) if s["k_creat"] > 0 else None
        profile = {
            "age": s["k_age"], "sex": sex, "egfr": egfr, "liver_disease": s["k_liver"],
            "pregnant": bool(s["k_preg"]) and sex == "Female",
            "breastfeeding": bool(s["k_bf"]) and sex == "Female",
            "genes": {g: s["g_" + g] for g in GENES if s["g_" + g] != "Not tested"},
            "allergies": [a.strip().lower() for a in s["k_allergies"].split(",") if a.strip()],
        }
        flags_by_drug, labels, dosings = {}, {}, {}
        for d in selected:
            labels[d] = row_dict("SELECT * FROM label_sections WHERE drug=?", (d,))
            dosings[d] = row_dict("SELECT * FROM dosing_sections WHERE drug=?", (d,)) if has_table("dosing_sections") else {}
            cpic = con.execute("SELECT DISTINCT genesymbol, cpiclevel FROM cpic_gene_drug_pairs "
                               "WHERE lower(drug_name)=? ORDER BY cpiclevel", (d,)).fetchall()
            flags_by_drug[d] = build_flags(profile, d, labels[d], dosings[d], cpic, selected)
        st.session_state.pop("llm_result", None)
        st.session_state["review"] = dict(selected=selected, candidate=candidate, profile=profile,
                                          flags=flags_by_drug, labels=labels, dosings=dosings)

review = st.session_state.get("review")
if not review:
    st.info("Fill in the details (or load a demo case in the sidebar) and press 'Run safety check'.")
    st.stop()

selected, candidate = review["selected"], review["candidate"]
profile, flags_by_drug = review["profile"], review["flags"]
BANNER = {"red": st.error, "amber": st.warning, "green": st.success}

st.markdown("---")
focus = candidate if candidate != "None" else None
overall = worst([verdict(f) for f in flags_by_drug.values()])
title, sub = VERDICT_TEXT[overall]
BANNER[overall](f"## {title}\n{sub}")
if focus:
    st.caption(f"{focus.capitalize()} on its own: {VERDICT_TEXT[verdict(flags_by_drug[focus])][0].lower()}. "
               "The headline above is the most serious result across all medicines in this profile.")
if profile.get("egfr") is not None:
    st.caption(f"Estimated kidney function (CKD-EPI 2021): eGFR about {profile['egfr']:.0f} mL/min/1.73 m2")

report = make_report(profile, flags_by_drug, selected, None if not focus else focus)
st.download_button("Download report for your pharmacist or doctor", data=report,
                   file_name="precisionrx_report.txt", mime="text/plain")

# ---- Optional plain-language explanation from a language model ----
with st.expander("Plain-language explanation (AI-generated, optional)"):
    st.caption("A language model rewrites the findings above in simple words. It does not make the safety "
               "decision, and its answer is replaced by a fixed text if it breaks a safety rule. "
               "It may make mistakes, so rely on the findings and your pharmacist.")
    consent = st.checkbox("I agree to send this summary (no name or contact details) to an external AI service",
                          key="llm_consent")
    if st.button("Explain in plain language", key="llm_go"):
        if not consent:
            st.warning("Please tick the consent box first.")
        else:
            with st.spinner("Writing the explanation..."):
                st.session_state["llm_result"] = explain(profile, flags_by_drug, selected,
                                                         None if candidate == "None" else candidate)
    res = st.session_state.get("llm_result")
    if res:
        st.write(res["text"])
        if res["source"] == "model":
            st.caption(f"Written by {res['model']}. Check it against the findings.")
        else:
            st.caption(f"Fixed template shown. {res['reason']}")

marks = ",".join("?" * len(NOISE))

# ---- Body view: where the adverse-event signals for these medicines cluster ----
st.markdown("---")
st.subheader("Body view")
if has_table("faers_signals"):
    m2 = ",".join("?" * len(selected))
    sig_all = con.execute(
        f"SELECT drug, reaction, CAST(ror_ci_low AS REAL) FROM faers_signals "
        f"WHERE signal='yes' AND drug IN ({m2}) AND reaction NOT IN ({marks})", selected + NOISE).fetchall()
    organ_data = summarize(sig_all)
    concerns = patient_concerns(profile)
    components.html(body_html(organ_data, concerns), height=570)
    organ_rows = [{"Organ system": ORGANS[k][0], "Level": LEVEL_NAME[level_from_count(len(v))],
                   "Signals": len(v),
                   "Examples": "; ".join(f"{e.capitalize()} ({d})" for d, e, _ in v[:3]),
                   "Patient factor": concerns.get(k, "")}
                  for k, v in organ_data.items() if v or k in concerns]
    if organ_rows:
        st.dataframe(pd.DataFrame(organ_rows), hide_index=True, use_container_width=True)
    st.caption("Shows where FDA adverse-event reports cluster for the selected medicines (statistical signals). "
               "It is not a prediction that harm will happen to this patient. Organ grouping uses keyword rules "
               "on event names and is approximate.")
else:
    st.info("Run steps 4 and 2 to load adverse-event signals for the body view.")

for d in selected:
    flags, label, dosing = flags_by_drug[d], review["labels"][d], review["dosings"][d]
    st.markdown("---")
    v = verdict(flags)
    st.header(f"{d.capitalize()}  -  {VERDICT_TEXT[v][0]}")
    if not flags:
        st.success("No items found in the saved data. This is not a clearance.")
    for x in flags:
        box = {"High": st.error, "Moderate": st.warning, "Info": st.info}[x["severity"]]
        box(f"**{x['severity']}**: {x['title']}")
        if x["detail"]:
            st.caption(x["detail"])

    t1, t2, t3, t4 = st.tabs(["Dosing (FDA label)", "ADMET", "Adverse-event signals", "Label excerpts"])
    with t1:
        st.caption("Dosing text as saved from the FDA label, for prescriber reference. "
                   "This app does not calculate a personal dose.")
        st.write(dosing.get("dosage_and_administration") or "Not loaded yet. Run step 6 and step 2.")
    with t2:
        if has_table("admet_properties"):
            p = row_dict("SELECT * FROM admet_properties WHERE drug=?", (d,))
            if p:
                a, b = st.columns([1, 2])
                if p.get("cid"):
                    a.image(f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{p['cid']}/PNG?image_size=300x300",
                            caption="Structure (PubChem)")
                b.write({"Molecular weight": p.get("mol_weight"), "XLogP": p.get("xlogp"), "TPSA": p.get("tpsa"),
                         "H-bond donors": p.get("hbd"), "H-bond acceptors": p.get("hba"),
                         "Lipinski rule of five passed": p.get("lipinski_pass")})
        else:
            st.write("Not loaded yet. Run step 7 and step 2.")
        if has_table("admet_ai_predictions"):
            ai = pd.read_sql_query("SELECT property AS Property, CAST(value AS REAL) AS Value "
                                   "FROM admet_ai_predictions WHERE drug=?", con, params=(d,))
            if not ai.empty:
                st.caption("Machine-learning ADMET estimates (ADMET-AI). Research-grade, not measurements.")
                st.dataframe(ai, hide_index=True, use_container_width=True)
    with t3:
        if has_table("faers_signals"):
            sig = pd.read_sql_query(
                f"SELECT reaction AS Reaction, CAST(a_reports AS INTEGER) AS Reports, CAST(prr AS REAL) AS PRR, "
                f"CAST(ror AS REAL) AS ROR, CAST(ror_ci_low AS REAL) AS 'ROR CI low' FROM faers_signals "
                f"WHERE drug=? AND signal='yes' AND reaction NOT IN ({marks}) "
                f"ORDER BY CAST(ror_ci_low AS REAL) DESC LIMIT 10", con, params=[d] + NOISE)
            st.dataframe(sig, hide_index=True, use_container_width=True) if not sig.empty else st.write("No statistical signals found.")
            st.caption("Statistical flags from FDA adverse event reports. Not proof of causation.")
        else:
            st.write("Run steps 4 and 2 to load signals.")
    with t4:
        for title_, key in [("Contraindications", "contraindications"), ("Warnings", "warnings"),
                            ("Drug interactions", "drug_interactions")]:
            if label.get(key):
                with st.expander(title_):
                    st.write(label[key])

# ---- pharmacist feedback: the daily improvement loop ----
st.markdown("---")
st.subheader("Pharmacist feedback (this is how the checks improve)")
st.caption("Do not enter names or contact details. Only the medicines, result and your comment are saved.")
st.radio("Does a pharmacist agree with this result?",
         ["Not reviewed", "Agrees", "Too strict (a flag was not needed)", "Missed something"], key="fb_choice")
st.text_input("Comment", key="fb_note")
if st.button("Save feedback"):
    os.makedirs(DATA, exist_ok=True)  # the folder may not exist when the app runs in the cloud
    path = os.path.join(DATA, "feedback_log.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["timestamp", "medicines", "candidate", "overall_result", "flag_titles", "feedback", "comment"])
        w.writerow([datetime.datetime.now().isoformat(timespec="seconds"), "; ".join(selected), candidate, overall,
                    " | ".join(x["title"] for f_ in flags_by_drug.values() for x in f_),
                    st.session_state["fb_choice"], st.session_state["fb_note"]])
    st.success("Feedback saved to rx_data/feedback_log.csv")
