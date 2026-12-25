import json

import httpx
import pytest
from django.core.exceptions import ImproperlyConfigured

from llm import provider
from llm.base import (
    EMBEDDING_DIMENSIONS,
    NOTHING_SPENT,
    BadModelReply,
    JsonRequest,
    ModelRefused,
    ModelUnavailable,
    Passage,
    Turn,
    Usage,
)
from llm.gemini import GeminiModel

KEY = "test-key"
REQUEST = JsonRequest(
    "plan",
    "правила",
    [Turn("user", "привет"), Turn("assistant", "да"), Turn("user", "как?")],
    {"type": "object"},
    100,
)


def _model(handler):
    return GeminiModel(
        api_key=KEY,
        base_url="https://llm.test/v1beta",
        model="small",
        embedding_model="vectors",
        timeout=1,
        transport=httpx.MockTransport(handler),
    )


def _answer(text='{"intent": "menu"}', reason="STOP", **extra):
    return {
        "candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": reason}],
        "usageMetadata": {
            "promptTokenCount": 10,
            "candidatesTokenCount": 5,
            "thoughtsTokenCount": 3,
        },
        **extra,
    }


def test_the_request_carries_the_key_in_a_header_and_the_history_in_order():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=_answer())

    reply = _model(handler).generate_json(REQUEST)
    assert (reply.data, reply.usage) == ({"intent": "menu"}, Usage(10, 8))
    assert seen[0].headers["x-goog-api-key"] == KEY and KEY not in str(seen[0].url)
    assert str(seen[0].url) == "https://llm.test/v1beta/models/small:generateContent"
    body = json.loads(seen[0].content)
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["generationConfig"] == {
        "responseMimeType": "application/json",
        "responseJsonSchema": {"type": "object"},
        "maxOutputTokens": 100,
    }


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        (_answer("не json"), BadModelReply),
        (_answer("[1]"), BadModelReply),
        (_answer('{"a": 1}', "MAX_TOKENS"), BadModelReply),
        (_answer("", "SAFETY"), ModelRefused),
        (_answer(promptFeedback={"blockReason": "OTHER"}), ModelRefused),
        ({"candidates": [], "usageMetadata": {"promptTokenCount": 10}}, BadModelReply),
    ],
)
def test_an_unusable_answer_still_reports_what_it_cost(payload, error):
    with pytest.raises(error) as caught:
        _model(lambda request: httpx.Response(200, json=payload)).generate_json(REQUEST)
    assert caught.value.usage.input_tokens == 10


@pytest.mark.parametrize(
    ("status", "error", "transient", "usage"),
    [
        (400, BadModelReply, None, NOTHING_SPENT),
        (403, ModelUnavailable, False, NOTHING_SPENT),
        (404, ModelUnavailable, False, NOTHING_SPENT),
        (429, ModelUnavailable, False, NOTHING_SPENT),
        (503, ModelUnavailable, True, None),
    ],
)
def test_refusals_of_the_provider_are_told_apart(status, error, transient, usage):
    body = {"error": {"status": "SOME_STATUS", "message": "quotes the request: секрет"}}
    response = httpx.Response(status, json=body, headers={"Retry-After": "17"})
    with pytest.raises(error) as caught:
        _model(lambda request: response).generate_json(REQUEST)
    assert "секрет" not in str(caught.value)
    assert caught.value.usage == usage
    if transient is not None:
        assert caught.value.transient is transient
    if status == 429:
        assert caught.value.retry_after == 17


def test_no_exception_quotes_the_key():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ModelUnavailable) as caught:
        _model(handler).generate_json(REQUEST)
    assert KEY not in repr(caught.value) + repr(caught.value.__cause__)
    assert caught.value.transient is False and caught.value.usage is None


def test_vectors_must_match_the_texts_in_number_and_size():
    good = {"values": [0.1] * EMBEDDING_DIMENSIONS}
    passages = [Passage("а", "б"), Passage("в", "г")]
    model = _model(lambda request: httpx.Response(200, json={"embeddings": [good, good]}))
    assert len(model.embed_passages(passages).vectors) == 2
    for wrong in ([good], [good, {"values": [0.1] * 3}], []):
        with pytest.raises(BadModelReply):
            _model(
                lambda request, w=wrong: httpx.Response(200, json={"embeddings": w})
            ).embed_passages(passages)


@pytest.mark.parametrize("content", ["made-up\nsecond-line", "made-up key", "made-up-\u00e9"])
def test_a_key_file_with_more_than_a_key_is_refused_unquoted(settings, tmp_path, content):
    # an http library quotes a header it refuses, so such a value must not reach one
    path = tmp_path / "provider-key"
    path.write_text(content, encoding="utf-8")
    settings.GEMINI_API_KEY_FILE = str(path)

    with pytest.raises(ImproperlyConfigured) as refused:
        provider._api_key()

    assert "made-up" not in str(refused.value)


def test_a_key_file_saved_with_a_byte_order_mark_is_read(settings, tmp_path):
    path = tmp_path / "provider-key"
    path.write_text("made-up\n", encoding="utf-8-sig")
    settings.GEMINI_API_KEY_FILE = str(path)

    assert provider._api_key() == "made-up"
