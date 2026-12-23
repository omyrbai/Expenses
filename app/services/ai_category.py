import json

from openai import OpenAI

from app.core.config import settings


def suggest_category(reason: str, transaction_type: str, categories: list) -> dict:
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

Rules:
1. Prefer an existing category whenever it reasonably matches.
2. Suggest a new category only if no existing category fits.
3. If the description is too vague, return uncertain.
4. Never invent an existing category ID.
5. Confidence must be between 0 and 1.
6. Return JSON only.

Return one of these structures:

Existing:
{{"status":"existing","category_id":123,"category_name":"Category name","confidence":0.95,"reason":"Explanation"}}

New:
{{"status":"new","category_id":null,"category_name":"New category name","confidence":0.95,"reason":"Explanation"}}

Uncertain:
{{"status":"uncertain","category_id":null,"category_name":null,"confidence":0.3,"reason":"Explanation"}}
"""

    response = client.chat.completions.create(
        model=settings.openai_model,
        max_tokens=250,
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

    if result.get("status") not in {"existing", "new", "uncertain"}:
        raise ValueError("Invalid AI category response.")

    confidence = float(result.get("confidence", 0))

    if not 0 <= confidence <= 1:
        raise ValueError("Invalid AI confidence score.")

    return result