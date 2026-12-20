"""
Optional language-model layer: turns the rules engine's findings into a calm, plain-language explanation.

The model NEVER makes the safety decision. The traffic light comes from the rules (rx_flags.py).
The model only rewrites findings that are already there, and its answer is rejected (replaced by a
fixed template) if it says a medicine is "safe", tells the person to take/stop/change something,
or mentions a dose.

Works with any OpenAI-compatible endpoint:
  OpenRouter (default):  OPENROUTER_API_KEY=...   OPENROUTER_MODEL=<model id>  (several ids separated by commas are tried in order)
  Local (e.g. Ollama):   LLM_BASE_URL=http://localhost:11434/v1   OPENROUTER_MODEL=<local model name>
Settings are read from environment variables or Streamlit secrets. Never put keys in GitHub.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

DEFAULT_MODEL = "google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free"  # tried in order; swap in a MedGemma id when listed
DEFAULT_URL = "https://openrouter.ai/api/v1"

SYSTEM_PROMPT = (
    "You explain the output of a medication-safety screening tool to a layperson. You receive findings "
    "produced by a rules engine from FDA labels, FDA adverse-event reports and CPIC guidelines.\n"
    "Rules:\n"
    "- Use ONLY the findings provided. Do not add medical facts, drugs, causes or numbers that are not in them.\n"
    "- Never say a medicine is safe or fine to take. Never tell the person to start, stop, skip or change a "
    "medicine. Never mention a dose.\n"
    "- For every HIGH or MODERATE finding, say in simple words what it means and what to ask a pharmacist or doctor.\n"
    "- Calm, kind tone. Under 180 words. Plain text, short paragraphs or a short list.\n"
    "- If there are no findings, say no problems were found in the checks and that this is not a guarantee."
)

FORBIDDEN = [
    r"\b(is|are|be|was)\s+(completely\s+|totally\s+|perfectly\s+)?safe\b", r"\bsafe to (take|use)\b",
    r"\byou (should|must|can|may) (safely )?(take|stop|start|increase|decrease|skip|continue)\b",
    r"\b(stop|start|skip|double) (taking|your)\b", r"\bno need to (worry|see|ask|consult)\b",
    r"\b\d+(\.\d+)?\s?(mg|mcg|µg|ug|ml|g|iu)\b", r"\b100\s?%",
]


def _setting(name, default=""):
    v = os.environ.get(name)
    if v:
        return v
    try:
        import streamlit as st
        return str(st.secrets[name])
    except Exception:
        return default


def build_prompt(profile, flags_by_drug, selected, candidate):
    age = profile.get("age")
    group = "child" if age is not None and age < 18 else "older adult" if age is not None and age >= 65 else "adult"
    facts = [f"Patient: {group}, {profile.get('sex', '')}"]
    if profile.get("pregnant"):
        facts.append("pregnant")
    if profile.get("liver_disease"):
        facts.append("known liver disease")
    if profile.get("egfr") is not None:
        facts.append(f"estimated kidney function eGFR about {profile['egfr']:.0f}")
    lines = ["; ".join(facts) + ".", "Medicines: " + ", ".join(
        d + (" (being considered)" if d == candidate else "") for d in selected) + ".", "Findings:"]
    n = 0
    for d in selected:
        for f in flags_by_drug.get(d, []):
            if f["severity"] == "Info":
                continue
            n += 1
            ev = (f.get("detail") or "")[:220]
            lines.append(f"- [{f['severity'].upper()}] {d}: {f['title']}" + (f" (evidence: {ev})" if ev else ""))
    if n == 0:
        lines.append("- none")
    return "\n".join(lines)


def fallback_text(flags_by_drug, selected):
    high = sum(1 for d in selected for f in flags_by_drug.get(d, []) if f["severity"] == "High")
    mod = sum(1 for d in selected for f in flags_by_drug.get(d, []) if f["severity"] == "Moderate")
    if high:
        return (f"Our checks found {high} high-priority item(s) and {mod} moderate item(s). Please show the report "
                "to a pharmacist or doctor and discuss these items before taking the medicine.")
    if mod:
        return (f"Our checks found {mod} item(s) worth a quick professional check. Please show the report to a "
                "pharmacist before taking the medicine.")
    return ("No problems were found in our checks. This is not a guarantee of safety, so follow your prescription "
            "and ask a pharmacist if you are unsure.")


def violates(text):
    return [p for p in FORBIDDEN if re.search(p, text, flags=re.I)]


def _post(url, headers, payload, timeout=60):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def explain(profile, flags_by_drug, selected, candidate, models=None):
    """Returns {'text', 'source': 'model'|'fallback', 'model', 'reason'}. Tries each model in turn."""
    base = _setting("LLM_BASE_URL", DEFAULT_URL).rstrip("/")
    model_list = models or [m.strip() for m in _setting("OPENROUTER_MODEL", DEFAULT_MODEL).split(",") if m.strip()]
    key = _setting("OPENROUTER_API_KEY", "")
    fb = fallback_text(flags_by_drug, selected)
    if not key and base == DEFAULT_URL:
        return {"text": fb, "source": "fallback", "model": model_list[0],
                "reason": "No OPENROUTER_API_KEY is set, so the fixed template is shown."}
    headers = {"Content-Type": "application/json", "X-Title": "PrecisionRx prototype"}
    if key:
        headers["Authorization"] = "Bearer " + key
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_prompt(profile, flags_by_drug, selected, candidate)}]
    reason = "no model answered"
    for model in model_list:
        payload = {"model": model, "temperature": 0.2, "max_tokens": 600, "messages": messages}
        try:
            data = _post(base + "/chat/completions", headers, payload)
            text = (data["choices"][0]["message"].get("content") or "").strip()
        except urllib.error.HTTPError as e:
            reason = f"{model} failed (HTTP {e.code})"
            time.sleep(2 if e.code == 429 else 0.5)
            continue
        except Exception as e:  # network, bad JSON, missing fields
            reason = f"{model} could not be reached ({type(e).__name__})"
            continue
        if not text:
            reason = f"{model} returned no text"
            continue
        if violates(text):
            reason = f"{model} broke a safety rule (said something was safe, gave an instruction or a dose)"
            continue
        return {"text": text, "source": "model", "model": model, "reason": ""}
    return {"text": fb, "source": "fallback", "model": model_list[0], "reason": reason + "."}
