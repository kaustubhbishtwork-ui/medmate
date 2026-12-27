import asyncio
import base64
import os
import time
from collections import Counter

import httpx
from fastapi import FastAPI, HTTPException, Request, Response

from backend.prompt import _GEMINI_PROMPT

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
LIMIT = 10 * 1024 * 1024
MAGIC = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n", "application/pdf": b"%PDF-"}
slots = asyncio.Semaphore(3)
counts = Counter()
window = 0


def admit(ip):
    global window
    minute = int(time.monotonic() // 60)
    if minute != window:
        counts.clear()
        window = minute
    if counts[ip] >= 5 or counts.total() >= 30:
        raise HTTPException(429, "Try again later")
    counts[ip] += 1


async def transcribe(data, mime):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise HTTPException(503, "Scanning unavailable")
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    parts = [{"text": _GEMINI_PROMPT}, {"inline_data": {
        "mime_type": mime, "data": base64.b64encode(data).decode("ascii")
    }}]
    try:
        async with httpx.AsyncClient(timeout=32) as client:
            result = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key},
                json={"contents": [{"parts": parts}], "generationConfig": {
                    "temperature": 0, "responseMimeType": "application/json",
                    "maxOutputTokens": 8192,
                }},
            )
            if result.status_code == 429:
                raise HTTPException(429, "Try again later")
            result.raise_for_status()
            text = result.json()["candidates"][0]["content"]["parts"][0]["text"]
            if not isinstance(text, str):
                raise ValueError
            return {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        raise HTTPException(502, "Scanning failed") from None


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/scan")
async def scan(request: Request, response: Response):
    mime = request.headers.get("content-type")
    if mime not in MAGIC:
        raise HTTPException(415)
    if int(request.headers.get("content-length", "0")) > LIMIT:
        raise HTTPException(413)
    admit(request.client.host if request.client else "unknown")
    if slots.locked():
        raise HTTPException(429)
    async with slots:
        data = bytearray()
        try:
            async with asyncio.timeout(20):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > LIMIT:
                        raise HTTPException(413)
                    data.extend(chunk)
        except TimeoutError:
            raise HTTPException(408)
        if not data.startswith(MAGIC[mime]):
            raise HTTPException(415)
        response.headers["Cache-Control"] = "no-store"
        return await transcribe(data, mime)
