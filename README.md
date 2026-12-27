# MedMate

A single-codebase Android and iOS mobile app built with **Python** and **Flet 1.2.0** (`flet==1.2.0`, pinned in `pyproject.toml`).

> **Not medical advice.** MedMate helps people read a lab report and organise medicines. It does not diagnose, prescribe, or store patient data.

## Features

### 1. My report (`src/labs.py`, `src/scanner.py`)
- **Report scanning:**
  - **Upload report:** Pick JPG, PNG, or PDF files via `ft.FilePicker` (works in the Flet companion app).
  - **Take photo** opens a silent camera preview on Android and iOS. Use Upload to select an existing report.
  - **Preview** with **Retake / replace** and **Remove** options.
  - **Text PDFs** are extracted **locally on your device** with `pypdf` (nothing is sent to Google).
  - **Photos & scanned PDFs** use Google's **Gemini API** over HTTPS (`httpx`) to copy out `Test Name Value Unit Reference Range` without guessing unreadable values. No Tesseract is used.
  - **Privacy and consent** — only after confirmation does the app send an image or scanned PDF through the Render backend to Gemini.
  - **Confirmation gate:** Extracted lines are placed in the editable text box, and you must tick **"I have checked these extracted lines against the original report"** before analyzing. Editing the text clears the tick.
  - Clear error messages for unsupported/large files, permission errors, no internet, service errors, rate limits, and blurry photos — manual typing always remains available.
- **Manual entry & analysis (`src/labs.py`):**
  - Multiline input, one test per line: `Name Value Unit ReferenceRange` (example: `Hemoglobin 10.2 g/dL 12.0 - 15.5`).
  - Supports closed ranges (`4.0 - 5.6`, `12.0–15.5`, `4.0 to 5.6`), one-sided bounds (`< 200`, `<= 100`, `> 40`, `>= 60`), and numbers with commas (`12,400`).
  - Flags each test **Low**, **High**, or **In range** using **only** the range printed on the report.
  - Shows a plain-language explanation card per test and suggests a question to ask a doctor for flagged tests.
  - Displays status with **both colour and words** (plus icons) for accessibility.
  - Explicitly lists every unreadable line — never skips lines silently.

### 2. My medicines (`src/meds.py`)
- Multiline input, one medicine per line (example: `Tab Metformin 500 mg 1-0-1 after food x 30 days`).
- Understands slot patterns (`1-0-1`, `1-1-1`, `1/2-0-1/2`, etc.), shorthands (`OD`, `BD`/`BID`, `TDS`/`TID`, `HS`), food timing (`before food`, `after food`, `with food`, `empty stomach`), and duration (`x 30 days`, `for 5 days`, `2 weeks`).
- **Never guesses times** for `SOS`, `as needed`, `PRN`, `weekly`, `monthly`, alternate-day, or unclear entries.
- Editable card for every entry with a mandatory **"I have checked this against the prescription"** checkbox before showing it in the schedule or calendar export.
- **Any edit immediately clears the verification checkbox.**
- Groups verified reminders by time of day (`Morning`, `Afternoon`, `Evening`, `Bedtime`) and exports RFC 5545 calendar reminders (`.ics`).

### Privacy & Design
- No login. The backend processes reports in memory. Review provider retention and privacy terms before using real reports.
- Clean teal Material 3 theme, large readable text, two tabs, built-in sample data for demos.


## Development

Use Python 3.11+ and run:

    uv sync --frozen --extra dev
    uv run --extra dev pytest
    uv run --extra dev flet run src/main.py

## Render

GitHub only needs render.yaml at the root and backend/main.py, backend/prompt.py and backend/requirements.txt for deployment. The mobile code and tests can live in the same private repository. Keep local environment files and signing credentials out of Git.

1. Connect the repository containing this revision in Render and create a Blueprint from render.yaml. Supply GEMINI_API_KEY only in the Render dashboard. Optionally set GEMINI_MODEL to a model supported by your account.
2. Check GET /health on the assigned HTTPS origin, then POST a synthetic JPEG to /scan with Content-Type image/jpeg. Health only checks service availability.
3. Set BACKEND_URL in src/scanner.py to that verified public HTTPS origin without /scan and rebuild. Leave it empty for local-only operation. Never put credentials in the URL, source or app assets.

The endpoint accepts raw JPEG, PNG and PDF bodies up to 10 MiB and checks file signatures. It allows three concurrent uploads/scans, five requests per observed client address and 30 total per minute per worker. Behind a proxy clients may share an address. Use one worker. Counters reset on restart. Set provider quotas and add shared limiting and authentication before wider distribution. Free service cold starts can exceed the app timeout. Retry after warmup.

## Android

Run the following from the repository root after setup.

    uv run --extra dev flet build apk
    adb install -r build/apk/app-release.apk

On Windows, if Flutter reports that plugins require symlink support, enable Developer Mode or rename only the generated build/flutter/windows directory to windows-unused and rerun the Android build.

Check the actual output filename in build/apk. Configure a private release keystore outside the project for distribution. The application root is src. Keep server files, tests and credentials outside it.

## iOS on a Mac

1. Install Xcode 15+ with iOS tooling, open it to accept the license and install components, and install CocoaPods 1.16+, uv and Python. Run the development setup above.
2. Run `uv run --extra dev flet build ios-simulator` and test file selection, local PDF extraction and calendar export.
3. Register org.medmate.medmate with your Apple Developer team or change bundle_id to an available identifier first. Install the matching certificate and provisioning profile in Xcode.
4. Run the signed build below with your team ID. Use Xcode or Transporter to distribute through TestFlight. Test camera grant, denial, capture, cancel and retake on a physical device.

    uv run --extra dev flet build ipa --ios-team-id YOUR_TEAM_ID

## Dependency checks

Flet, flet-camera and flet-permission-handler target Android and iOS at 1.2.0. HTTPX and pypdf use pure Python for the operations here. Pillow resizing is optional on desktop and omitted from mobile requirements. FastAPI and Uvicorn run separately on Render. All 15 Python runtime packages resolved with binary-only checks for CPython 3.14 on arm64 iOS and arm64/x86_64 iOS simulators. Flutter plugins still need Mac compilation and physical device testing.

[Flet Android](https://flet.dev/docs/publish/android/) · [Flet iOS](https://flet.dev/docs/publish/ios/) · [Render Blueprints](https://render.com/docs/blueprint-spec)
