
import json

from openai import OpenAI

from app.core.config import settings


def suggest_category_and_unit(
    reason: str,
    transaction_type: str,
    categories: list,
    allowed_units: list[str],
) -> dict:

    if not settings.openai_api_key:
        raise ValueError("AI API key is not configured.")

    client = OpenAI(
        api_key=settings.openai_api_key,
        base_url="https://api.groq.com/openai/v1",
    )

    category_data = [
        {
            "id": category.id,
            "name": category.name,
            "description": category.description,
            "examples": category.examples,
            "aliases": [
                alias.alias for alias in category.aliases
            ],
        }
        for category in categories
    ]

    prompt = f"""
You classify household financial transactions.

Transaction type: {transaction_type}
Description: {reason}

Existing categories:
{json.dumps(category_data, ensure_ascii=False)}

Allowed units:
{json.dumps(allowed_units, ensure_ascii=False)}

Your task is to suggest BOTH a category and a unit.

CATEGORY RULES:
1. Prefer an existing category whenever it reasonably matches.
2. Suggest a new category only if no existing category fits.
3. If the description is too vague, return uncertain.
4. Never invent an existing category ID.

UNIT RULES:
1. Choose only from the allowed units listed above.
2. Never invent a new unit.
3. If the unit cannot be determined reliably, return null.
4. Consider the actual item or service being purchased.
5. Do not confuse the transaction amount with quantity.

GENERAL RULES:
1. Category confidence and unit confidence must each be between 0 and 1.
2. Explain your reasoning briefly.
3. Return valid JSON only.

Return this structure:

{{
    "status": "existing",
    "category_id": 123,
    "category_name": "Category name",
    "confidence": 0.95,
    "reason": "Category explanation",
    "unit": "kg",
    "unit_confidence": 0.90,
    "unit_reason": "The item is normally measured in kilograms."
}}

For a new category, use:
"status": "new",
"category_id": null,
"category_name": "New category name"

For an uncertain category, use:
"status": "uncertain",
"category_id": null,
"category_name": null

If the unit is uncertain, use:
"unit": null,
"unit_confidence": 0,
"unit_reason": "The unit cannot be determined."
"""

    response = client.chat.completions.create(
        model=settings.openai_model,
        max_tokens=400,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": """
You are a careful household expense categorization assistant.

You understand Uzbek, Karakalpak, Russian and English.

Karakalpak users often type simplified Latin spellings
without apostrophes because of keyboard convenience.

Recognize these spelling conventions:

- a' or a -> á (when context indicates á)
- g' or g -> ǵ (when context indicates ǵ)
- o' or o -> ó (when context indicates ó)
- n' or n -> ń (when context indicates ń)
- u' or u -> ú (when context indicates ú)
- i may represent ı in Karakalpak words.

Examples:
- goza and g'oza may mean ǵoza.
- Do not assume every ordinary g, a, o, n, u or i
  should be replaced.
- Interpret spelling using the surrounding context.

Understand the intended meaning even when users omit
apostrophes or use simplified spelling.

Do not modify the original transaction description.
"""
            },
            {
                "role": "user",
                "content": prompt,
            },
        ],
        temperature=0.1,
    )

    result = json.loads(response.choices[0].message.content)

    if result.get("status") not in {
        "existing", "new", "uncertain"
    }:
        raise ValueError("Invalid AI category response.")

    category_confidence = float(
        result.get("confidence", 0)
    )

    unit_confidence = float(
        result.get("unit_confidence", 0)
    )

    if not 0 <= category_confidence <= 1:
        raise ValueError("Invalid category confidence.")

    if not 0 <= unit_confidence <= 1:
        raise ValueError("Invalid unit confidence.")

    unit = result.get("unit")

    if unit not in allowed_units:
        unit = None
        unit_confidence = 0

    result["unit"] = unit
    result["confidence"] = category_confidence
    result["unit_confidence"] = unit_confidence

    return result
