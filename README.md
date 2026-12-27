# MedMate

A single-codebase Android and iOS mobile app built with **Python** and **Flet 1.2.0** (`flet==1.2.0`, pinned in `pyproject.toml`).

> **Not medical advice.** MedMate helps people read a lab report and organise medicines. It does not diagnose, prescribe, or store patient data.

## Features

### 1. My report (`src/labs.py`, `src/scanner.py`)
- **Report scanning:**
  - **Upload report:** Pick JPG, PNG, or PDF files via `ft.FilePicker` (works in the Flet companion app).
  - **Take photo:** In the Flet companion app, opens your phone's photo picker (`FilePickerFileType.IMAGE`) with a clear note to snap the photo in your Camera app first. *(Direct in-app live camera requires `flet-camera` in a standalone APK/IPA build.)*
  - **Preview** with **Retake / replace** and **Remove** options.
  - **Text PDFs** are extracted **locally on your device** with `pypdf` (nothing is sent to Google).
  - **Photos & scanned PDFs** use Google's **Gemini API** over HTTPS (`httpx`) to copy out `Test Name Value Unit Reference Range` without guessing unreadable values. No Tesseract is used.
  - **Privacy & consent:** `GEMINI_API_KEY` is loaded from a local `.env` file in the project folder (copy `.env.example` to `.env`). The app never asks for, prints, logs, or commits the key, and `.env` is excluded from git and app builds (`[tool.flet.app] exclude`). Images/scanned PDFs are sent to Google **only** after you tick the explicit consent checkbox. If the key is missing, a clear message is shown and manual typing keeps working.
  - **Confirmation gate:** Extracted lines are placed in the editable text box, and you must tick **"I have checked these extracted lines against the original report"** before analyzing. Editing the text clears the tick.
  - Clear error messages for unsupported/large files, permission errors, no internet, wrong API key, rate limits, and blurry photos — manual typing always remains available.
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
- No login, no MedMate backend server, and no persistence of patient data (photos and scanned PDFs are sent only to Google's Gemini API when you consent).
- Clean teal Material 3 theme, large readable text, two tabs, built-in sample data for demos.

## Project Structure

```text
medmate/
├── pyproject.toml       # Pinned flet==1.2.0, pytest dev dependency, [tool.flet] config
├── README.md
├── src/
│   ├── main.py          # Flet UI
│   ├── labs.py          # Lab report parser & plain-language explainer
│   ├── meds.py          # Medicine parser, schedule builder & .ics generator
│   └── scanner.py       # File validation, pypdf extraction & Gemini API client
└── tests/
    ├── test_labs.py     # pytest tests for labs.py
    ├── test_meds.py     # pytest tests for meds.py
    └── test_scanner.py  # pytest tests for scanner.py
```

## Setup & Running Locally

Requires **Python 3.10+** and [uv](https://docs.astral.sh/uv/) (or `pip`).

```bash
cd medmate
uv sync --extra dev
```

For photo/scanned-PDF reading with Gemini, copy `.env.example` to `.env` and add your key:
```bash
cp .env.example .env
# Then set GEMINI_API_KEY=... in .env (never committed, excluded from app builds)
```

Run tests:
```bash
uv run pytest
```

Run the app on your computer:
```bash
uv run flet run src/main.py
```

## Running on a Phone (Live Preview)

1. Install the **Flet** app on your phone from Google Play (Android) or the App Store (iOS).
2. Connect your computer and phone to the **same Wi-Fi network**.
3. Run:
   ```bash
   uv run flet run --android src/main.py
   # or for iOS
   uv run flet run --ios src/main.py
   ```
4. Scan the QR code shown in your terminal with the Flet app (or your phone camera).

## Building Standalone Packages

### Android APK
Can be built on Windows, macOS, or Linux. On the first run, Flet will set up/download the required Flutter, Java, and Android SDK tooling.

```bash
uv run flet build apk
```

For Google Play distribution, build an App Bundle instead:
```bash
uv run flet build aab
```

### iOS IPA
Building an `.ipa` **requires macOS** with **Xcode**, **CocoaPods**, and an **Apple Developer Program** account (bundle ID, signing certificate, and provisioning profile).

```bash
# For iOS Simulator testing (macOS only)
uv run flet build ios-simulator

# For real devices / TestFlight / App Store
uv run flet build ipa \
  --ios-team-id "YOUR_TEAM_ID" \
  --ios-signing-certificate "Apple Distribution" \
  --ios-provisioning-profile "Your_Profile_Name"
```

## What Could Not Be Tested in This Environment

- **Interactive UI rendering and small-screen layout** on a real Android/iOS device or Flet mobile client (no emulator/phone attached).
- **Live `ft.FilePicker.pick_files` and `ft.FilePicker.save_file` dialogs** on Android and iOS scoped storage.
- **Live Gemini API calls** with a real API key and real lab report photos/scanned PDFs (Gemini responses, blurry image, invalid key, rate limit, and no-internet cases were tested with mocked `httpx` transports).
- **Android APK compilation (`flet build apk`)** — requires Flutter/Android SDK tooling.
- **iOS IPA compilation (`flet build ipa`)** — requires macOS, Xcode, and Apple Developer signing credentials.
- **In-app live camera (`flet-camera`)** — not included in Option A because it requires a standalone APK/IPA build instead of the generic Flet companion app.
