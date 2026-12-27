_GEMINI_PROMPT = (
    "Transcribe a medical lab report image or scanned PDF into JSON.\n"
    "Return a JSON object with this exact shape:\n"
    '{"status": "ok", "rows": ['
    '{"name": "...", "value": "...", "unit": "...", "reference_range": "...", '
    '"range_bands": [{"label": "...", "limits": "..."}]}]}\n'
    "Rules:\n"
    "- Produce ONE object per lab test. Join a test's name, value, unit, and range even when they span multiple lines.\n"
    "- NEVER treat 'Method:', 'Instrument:', 'Specimen:', 'Sample:', 'Remark:', or patient header lines as tests.\n"
    "- Copy ONLY what is clearly printed on the page.\n"
    "- NEVER guess, infer, estimate, or invent any missing value, unit, or reference range.\n"
    "- If a field is not printed, leave it as \"\" (or [] for range_bands).\n"
    "- For banded ranges (e.g. Desirable <200 / Borderline 200-240 / High >240), put each band in range_bands "
    "with its exact printed label and limits, and leave reference_range as \"\".\n"
    "- Preserve numbers, commas (including Indian commas like 1,25,000), word results (Positive/Negative), "
    "and age/sex ranges exactly as printed.\n"
    "- Omit personal identifiers (patient name, ID, phone, address, doctor name).\n"
    "- If the whole image is too blurry, dark, or not a lab report, return:\n"
    '  {"status": "blurry", "rows": []}\n'
    "- Do not calculate High/Low/Normal, and do not add commentary, markdown, or diagnoses."
)
