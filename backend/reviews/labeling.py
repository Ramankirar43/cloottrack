import json

from django.conf import settings
from openai import OpenAI

from .models import ReviewLabel


class LabelingError(Exception):
    pass


def _client_and_model():
    provider = settings.LLM_PROVIDER
    if provider == "auto":
        provider = "groq" if settings.GROQ_API_KEY else "openai"

    if provider == "groq":
        api_key = settings.GROQ_API_KEY
        base_url = "https://api.groq.com/openai/v1"
        default_model = "openai/gpt-oss-20b"
        key_name = "GROQ_API_KEY"
    elif provider == "openai":
        api_key = settings.OPENAI_API_KEY
        base_url = None
        default_model = "gpt-4o-mini"
        key_name = "OPENAI_API_KEY"
    else:
        raise LabelingError("Set LLM_PROVIDER to auto, openai, or groq.")

    if not api_key:
        raise LabelingError(f"Theme analysis requires {key_name}. Add it to .env and restart the app.")

    client_options = {"api_key": api_key, "timeout": 120.0, "max_retries": 2}
    if base_url:
        client_options["base_url"] = base_url
    return OpenAI(**client_options), settings.LLM_MODEL or default_model, provider


RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "review_labels",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "labels": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "review_id": {"type": "string"},
                            "theme": {"type": "string"},
                            "sub_theme": {"type": "string"},
                            "sentiment": {
                                "type": "string",
                                "enum": ["positive", "negative", "neutral"],
                            },
                        },
                        "required": ["review_id", "theme", "sub_theme", "sentiment"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["labels"],
            "additionalProperties": False,
        },
    },
}


def classify_reviews(reviews):
    return _classify_reviews(reviews, retry_missing=True)


def _classify_in_small_groups(reviews):
    labels = []
    for start in range(0, len(reviews), 5):
        labels.extend(
            _classify_reviews(reviews[start : start + 5], retry_missing=False)
        )
    return labels


def _classify_reviews(reviews, retry_missing):
    client, model, provider = _client_and_model()
    review_payload = [
        {"review_id": review.review_id, "review_text": review.review_text[:10000]}
        for review in reviews
    ]
    messages = [
        {
            "role": "system",
            "content": (
                "Classify each app-store review into every distinct customer-experience theme "
                "it discusses. Discover concise theme and sub-theme names from the review text; "
                "do not use a fixed taxonomy. Keep naming consistent across this request. "
                "Return exactly one label per (review, theme). Use sentiment positive, negative, "
                "or neutral for that theme. For empty text, spam, or content with no meaningful "
                "product feedback, use exactly one label with theme NONE, sub_theme NONE, "
                "sentiment neutral. Return only a valid JSON object with a labels array; each "
                "item must contain review_id, theme, sub_theme, sentiment. Do not invent review "
                "IDs or include markdown or extra text."
            ),
        },
        {
            "role": "user",
            "content": json.dumps({"reviews": review_payload}, ensure_ascii=False),
        },
    ]
    request_options = {"model": model, "temperature": 0, "messages": messages}
    if provider == "groq":
        response = client.chat.completions.create(**request_options)
    else:
        response = client.chat.completions.create(
            **request_options,
            response_format=RESPONSE_FORMAT,
        )
    try:
        content = response.choices[0].message.content
        decoded = json.loads(content or "")
        raw_labels = decoded["labels"]
    except (IndexError, KeyError, TypeError, json.JSONDecodeError) as exc:
        if retry_missing:
            return _classify_in_small_groups(reviews)
        raise LabelingError("The LLM returned an invalid labels response.") from exc
    if not isinstance(raw_labels, list):
        raise LabelingError("The LLM response must contain a labels array.")

    review_by_id = {review.review_id: review for review in reviews}
    seen = set()
    duplicate_review_ids = set()
    labels = []
    for raw in raw_labels:
        if not isinstance(raw, dict):
            raise LabelingError("The LLM returned a label that is not an object.")
        review_id = str(raw.get("review_id", "")).strip()
        theme = str(raw.get("theme", "")).strip()
        sub_theme = str(raw.get("sub_theme", "")).strip()
        sentiment = str(raw.get("sentiment", "")).strip().lower()
        if review_id not in review_by_id:
            raise LabelingError("The LLM returned a label for an unknown review.")
        if not theme or not sub_theme:
            raise LabelingError(f"The LLM returned an empty theme for review {review_id}.")
        if sentiment not in ReviewLabel.Sentiment.values:
            raise LabelingError(f"The LLM returned an invalid sentiment for review {review_id}.")
        if theme.upper() == "NONE":
            theme, sub_theme, sentiment = "NONE", "NONE", ReviewLabel.Sentiment.NEUTRAL
        key = (review_id, theme.casefold())
        if key in seen:
            duplicate_review_ids.add(review_id)
            continue
        seen.add(key)
        labels.append(
            ReviewLabel(
                review=review_by_id[review_id],
                theme=theme,
                sub_theme=sub_theme,
                sentiment=sentiment,
            )
        )

    missing = set(review_by_id) - {review_id for review_id, _ in seen}
    retry_ids = missing | duplicate_review_ids
    if retry_ids:
        if retry_missing:
            labels = [
                label for label in labels if label.review.review_id not in retry_ids
            ]
            retry_reviews = [
                review for review in reviews if review.review_id in retry_ids
            ]
            return labels + _classify_in_small_groups(retry_reviews)
        if duplicate_review_ids:
            review_id = sorted(duplicate_review_ids)[0]
            raise LabelingError(f"The LLM returned duplicate themes for review {review_id}.")
        raise LabelingError(
            "The LLM did not return labels for every review; missing "
            + ", ".join(sorted(missing)[:5])
            + "."
        )
    return labels
