"""
Body view: turns statistical adverse-event signals (FAERS) for the selected medicines into an
organ-level map of a human body, plus patient-specific concerns (kidney function, liver disease).

IMPORTANT: this is a visual summary of where adverse-event reports cluster for these medicines.
It is not a prediction that harm will happen to this patient. Organ assignment uses keyword rules
on MedDRA-style event names (a quick approximation, not the licensed MedDRA hierarchy).
"""
import html
import re

# organ id -> (label, regex on lower-case event name)
ORGANS = {
    "brain":   ("Brain & nervous system", r"dizz|headache|seizure|convuls|syncope|confus|somnol|sedat|tremor|neuropath|paraesthes|cerebr|stroke|ataxia|amnesia|depress|suicid|anxiety|agitat|halluc|insomnia|psych|coma|encephal|serotonin syndrome|dementia|cognit|paralys|migraine|restless|hypoaesthes"),
    "heart":   ("Heart & blood vessels", r"cardi|myocardial|arrhythm|tachycard|bradycard|palpitat|qt |electrocardiogram|atrial|ventricular|angina|heart|hypertens|hypotens|oedema peripheral|edema peripheral|chest pain|thrombosis|embol|vascular|flushing"),
    "lungs":   ("Lungs & airways", r"dyspn|cough|pneumon|respirat|asthma|bronch|pulmonary|hypox|pleural|wheez|apnoea|lung"),
    "liver":   ("Liver", r"hepat|liver|jaundice|transaminase|alanine|aspartate|bilirubin|cholest|cirrhosis|gamma-glutamyl"),
    "gut":     ("Stomach & gut", r"nausea|vomit|diarrh|constipat|abdominal|gastr|dyspep|intestin|colitis|oesophag|esophag|pancrea|stomach|melaena|flatul|ileus|duoden|peptic|ulcer|dysphag|bowel|rectal"),
    "kidneys": ("Kidneys & urinary tract", r"renal|kidney|nephr|creatinine|urine|proteinuria|dialysis|urinary|bladder|cystitis|haematuria|oliguria"),
    "muscles": ("Muscles & joints", r"myalgia|muscle|myopath|rhabdo|arthralg|joint|back pain|bone|fractur|osteo|tendon|pain in extremity|musculoskeletal|cramp|arthritis"),
    "skin":    ("Skin & allergy", r"rash|prurit|urticaria|erythema|stevens|epidermal necrolysis|dermat|alopecia|skin|blister|angioedema|anaphyla|hypersensitiv|hyperhidrosis|photosens|eczema"),
    "blood":   ("Blood & clotting", r"anaemia|anemia|thrombocytopen|neutropen|leukopen|agranulocyt|pancytopen|haemorrhage|hemorrhage|bleed|bruis|contusion|international normalised ratio|haematoma|epistaxis|coagul|platelet|white blood cell|haemoglobin"),
    "metabolic": ("Metabolism & hormones", r"hypoglyc|hyperglyc|diabetes|acidosis|hyponatr|hypokal|hyperkal|hypomagn|thyroid|weight|appetite|blood glucose|dehydrat|electrolyte|gout|hyperuric|cholesterol|lipid"),
}
COLORS = {0: "#E5E7EB", 1: "#FDE68A", 2: "#FB923C", 3: "#DC2626"}
LEVEL_NAME = {0: "No signals", 1: "Low", 2: "Medium", 3: "High"}
_PATTERNS = {k: re.compile(v[1]) for k, v in ORGANS.items()}


def classify(event):
    """Organs an event name belongs to (can be several, can be none)."""
    e = event.lower()
    return [k for k, p in _PATTERNS.items() if p.search(e)]


def level_from_count(n):
    return 0 if n == 0 else 1 if n <= 2 else 2 if n <= 5 else 3


def summarize(signal_rows):
    """signal_rows: iterable of (drug, event, strength). Returns {organ: [(drug, event, strength), ...]}."""
    out = {k: [] for k in ORGANS}
    for drug, event, strength in signal_rows:
        for organ in classify(event):
            out[organ].append((drug, event, strength))
    for k in out:
        out[k].sort(key=lambda t: -(t[2] or 0))
    return out


def patient_concerns(profile):
    """Organs where this patient's own details raise the stakes."""
    c = {}
    egfr = profile.get("egfr")
    if egfr is not None and egfr < 60:
        c["kidneys"] = f"Reduced kidney function (eGFR about {egfr:.0f})"
    if profile.get("liver_disease"):
        c["liver"] = "Known liver disease"
    return c


def _tip(organ, items):
    label = ORGANS[organ][0]
    if not items:
        return f"{label}: no signals for these medicines"
    top = "; ".join(f"{e.lower()} ({d})" for d, e, _ in items[:4])
    return f"{label}: {len(items)} signal(s). Examples: {top}"


def body_html(data, concerns=None):
    """Self-contained HTML (inline SVG) of a human body coloured by organ level."""
    concerns = concerns or {}
    lv = {k: level_from_count(len(v)) for k, v in data.items()}
    col = {k: COLORS[lv[k]] for k in ORGANS}
    tip = {k: html.escape(_tip(k, data[k]) + (f" | Patient: {concerns[k]}" if k in concerns else "")) for k in ORGANS}

    def ring(k, shape):
        return shape.replace("/>", ' fill="none" stroke="#2563EB" stroke-width="2.5" stroke-dasharray="4 3"/>') if k in concerns else ""

    body_fill = "#F3F4F6"
    skin_stroke = col["skin"] if lv["skin"] else "#9CA3AF"
    skin_w = 3 + 2 * lv["skin"]
    musc = col["muscles"]
    svg = f'''
<svg viewBox="0 0 260 520" width="260" height="520" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Body map">
  <g stroke="{skin_stroke}" stroke-width="{skin_w}" fill="{body_fill}">
    <title>{tip["skin"]}</title>
    <ellipse cx="130" cy="48" rx="30" ry="36"/>
    <rect x="118" y="80" width="24" height="22" rx="6"/>
    <path d="M86 104 Q130 92 174 104 L180 290 Q130 304 80 290 Z"/>
    <rect x="52" y="108" width="28" height="150" rx="14" transform="rotate(8 66 108)"/>
    <rect x="180" y="108" width="28" height="150" rx="14" transform="rotate(-8 194 108)"/>
    <rect x="88" y="290" width="38" height="200" rx="18"/>
    <rect x="134" y="290" width="38" height="200" rx="18"/>
  </g>
  <g fill="{musc}" opacity="0.75" stroke="none"><title>{tip["muscles"]}</title>
    <rect x="58" y="125" width="16" height="115" rx="8" transform="rotate(8 66 125)"/>
    <rect x="186" y="125" width="16" height="115" rx="8" transform="rotate(-8 194 125)"/>
    <rect x="97" y="318" width="20" height="150" rx="10"/>
    <rect x="143" y="318" width="20" height="150" rx="10"/>
  </g>
  <g><title>{tip["lungs"]}</title>
    <ellipse cx="108" cy="150" rx="22" ry="34" fill="{col["lungs"]}" stroke="#6B7280"/>
    <ellipse cx="152" cy="150" rx="22" ry="34" fill="{col["lungs"]}" stroke="#6B7280"/></g>
  <g><title>{tip["heart"]}</title>
    <path d="M130 186 C108 168 112 146 130 156 C148 146 152 168 130 186 Z" fill="{col["heart"]}" stroke="#6B7280"/></g>
  <g><title>{tip["liver"]}</title>
    <ellipse cx="108" cy="212" rx="30" ry="15" fill="{col["liver"]}" stroke="#6B7280"/>{ring("liver", '<ellipse cx="108" cy="212" rx="34" ry="19"/>')}</g>
  <g><title>{tip["gut"]}</title>
    <ellipse cx="152" cy="218" rx="20" ry="14" fill="{col["gut"]}" stroke="#6B7280"/>
    <rect x="108" y="238" width="52" height="40" rx="14" fill="{col["gut"]}" stroke="#6B7280"/></g>
  <g><title>{tip["kidneys"]}</title>
    <ellipse cx="96" cy="244" rx="8" ry="13" fill="{col["kidneys"]}" stroke="#6B7280"/>
    <ellipse cx="164" cy="244" rx="8" ry="13" fill="{col["kidneys"]}" stroke="#6B7280"/>
    {ring("kidneys", '<ellipse cx="96" cy="244" rx="12" ry="17"/>')}{ring("kidneys", '<ellipse cx="164" cy="244" rx="12" ry="17"/>')}</g>
  <g><title>{tip["brain"]}</title>
    <ellipse cx="130" cy="42" rx="22" ry="20" fill="{col["brain"]}" stroke="#6B7280"/></g>
</svg>'''

    def pill(k):
        c = "#fff" if lv[k] == 3 else "#111827"
        ring_css = "outline:2px dashed #2563EB;outline-offset:2px;" if k in concerns else ""
        return (f'<div title="{tip[k]}" style="background:{col[k]};color:{c};padding:6px 10px;border-radius:999px;'
                f'font:600 12px sans-serif;margin:4px 0;{ring_css}">{html.escape(ORGANS[k][0])}: {LEVEL_NAME[lv[k]]}</div>')

    legend = "".join(
        f'<span style="display:inline-block;width:12px;height:12px;background:{COLORS[i]};border-radius:3px;margin:0 4px 0 10px"></span>{LEVEL_NAME[i]}'
        for i in range(4))
    return f'''<div style="font-family:sans-serif;background:#fff;border-radius:12px;padding:12px;display:flex;gap:24px;align-items:flex-start;color:#111827">
  {svg}
  <div style="min-width:230px"><div style="font:700 14px sans-serif;margin-bottom:6px">Also affected</div>
    {pill("skin")}{pill("blood")}{pill("metabolic")}
    <div style="font:12px sans-serif;margin-top:14px;color:#374151">{legend}</div>
    <div style="font:12px sans-serif;margin-top:8px;color:#374151">Dashed blue ring = this patient's own risk factor.<br>Hover over an organ for details.</div></div>
</div>'''
