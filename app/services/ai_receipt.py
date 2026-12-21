import base64, json
from openai import OpenAI
from fastapi import HTTPException
from app.core.config import settings

def extract_receipt(raw: bytes, mime: str) -> dict:
    if not settings.openai_api_key:
        raise HTTPException(503, "AI receipt extraction is not configured.")
    if mime not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(415, "Use a JPEG, PNG or WEBP image.")
    encoded = base64.b64encode(raw).decode("ascii")
    prompt = '''Read this receipt and return JSON only:
{"shop":string|null,"date":"YYYY-MM-DD"|null,"items":[{"name":string,"quantity":number|null,"unit":string|null,"unit_price":number|null,"total":number|null}],"total":number|null,"currency":string|null,"notes":string|null}
Do not guess unreadable values; use null. Amounts must be numeric.'''
    try:
        client = OpenAI(
            api_key=settings.openai_api_key,
            base_url="https://api.groq.com/openai/v1"
        )
        response = client.chat.completions.create(
            model=settings.openai_model,
            response_format={"type": "json_object"},
            messages=[{"role":"user","content":[{"type":"text","text":prompt},{"type":"image_url","image_url":{"url":f"data:{mime};base64,{encoded}","detail":"high"}}]}],
            max_tokens=2000,
        )
        return json.loads(response.choices[0].message.content)
    except Exception as exc:
        raise HTTPException(502, f"Receipt extraction failed: {str(exc)[:200]}")
