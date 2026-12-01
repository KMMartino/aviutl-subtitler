"""Small experimental Decisions requests with validated typed answers."""
from typing import Any
import json
import urllib.request


def validate_answers(result: dict[str, Any], questions: list[dict[str, Any]]) -> None:
    answers = result.get("answers", [])
    if len(answers) != len(questions):
        raise ValueError("Decision answer count differs from questions")
    for answer, question in zip(answers, questions):
        if answer.get("name") != question.get("name"):
            raise ValueError("Decision answer identity differs from question")
        if answer.get("type") == "refusal":
            continue
        if answer.get("type") != question["type"]:
            raise ValueError("Decision answer type differs from question")
        if question["type"] == "predicate":
            probability = answer.get("probability")
            if not isinstance(probability, (int, float)) or isinstance(probability, bool) or not 0 <= probability <= 1:
                raise ValueError("Invalid predicate probability")
        else:
            confidence = answer.get("confidence")
            if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not 0 <= confidence <= 1:
                raise ValueError("Invalid decision confidence")
            if question["type"] == "choice":
                valid = [(type(o["value"]), o["value"]) for o in question["choices"]]
                if (type(answer.get("choice")), answer.get("choice")) not in valid:
                    raise ValueError("Unknown typed choice")
            if question["type"] == "score":
                score = answer.get("score")
                if not isinstance(score, (int, float)) or isinstance(score, bool) or not 0 <= score <= len(question["levels"]) - 1:
                    raise ValueError("Invalid ordinal score")


def inspect_decisions(payload: dict[str, Any], api_key: str) -> dict[str, Any]:
    from .perplexity_decisions import MODELS, inspect
    if payload.get('model') in MODELS:
        if not api_key:
            raise ValueError('Missing Perplexity API key')
        perplexity_result = inspect(payload, api_key)
        validate_answers(perplexity_result, payload['questions'])
        return perplexity_result
    if payload.get("model") != "gpt-6-luna" or not payload.get("questions"):
        raise ValueError("Experimental decisions require Luna and explicit questions")
    if not api_key:
        raise ValueError("Missing project API key")
    request = urllib.request.Request(
        "https://api.openai.com/v1/decisions", data=json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        result: dict[str, Any] = json.loads(response.read())
    validate_answers(result, payload["questions"])
    return result
