"""gemini over its rest api; generateContent keeps no conversation on the provider's side, the service sends the history"""

import json
import logging

import httpx

from llm.base import (
    EMBEDDING_BATCH,
    EMBEDDING_DIMENSIONS,
    NOTHING_SPENT,
    BadModelReply,
    EmbeddingReply,
    JsonReply,
    JsonRequest,
    ModelRefused,
    ModelUnavailable,
    Passage,
    Usage,
)

logger = logging.getLogger("assistant.gemini")

_REFUSALS = frozenset({"SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "RECITATION"})
# an outage is worth another attempt; repeating after a 429 only adds to the quota it is about
_TRANSIENT = frozenset({500, 502, 503, 504})


def _status_of(response: httpx.Response) -> str:
    # the message of an error may quote the request, so only its short status is kept
    try:
        return str(response.json()["error"].get("status") or response.status_code)[:60]
    except Exception:
        return str(response.status_code)


def _retry_after(response: httpx.Response) -> int | None:
    value = response.headers.get("Retry-After", "")
    return int(value) if value.isdigit() else None


class GeminiModel:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        embedding_model: str,
        timeout: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.name = model
        self.embedding_name = embedding_model
        # the key travels in a header only: a url ends up in logs and in the text of exceptions
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"x-goog-api-key": api_key},
            timeout=httpx.Timeout(timeout, connect=5),
            follow_redirects=False,
            transport=transport,
        )

    def _post(self, path: str, body: dict) -> dict:
        try:
            response = self._client.post(path, json=body)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ModelUnavailable("connect", NOTHING_SPENT, transient=True) from exc
        except httpx.HTTPError as exc:
            raise ModelUnavailable(type(exc).__name__) from exc
        if response.status_code == 200:
            try:
                return response.json()
            except ValueError as exc:
                raise BadModelReply("the body is not json") from exc
        status = _status_of(response)
        if response.status_code in _TRANSIENT:
            raise ModelUnavailable(status, transient=True)
        if response.status_code == 400:
            # this request alone is at fault, so the others go on
            logger.error("provider refused the request", extra={"status": status})
            raise BadModelReply(status, NOTHING_SPENT)
        if response.status_code != 429:
            logger.error("provider refused the key or the model", extra={"status": status})
        raise ModelUnavailable(status, NOTHING_SPENT, retry_after=_retry_after(response))

    def generate_json(self, request: JsonRequest) -> JsonReply:
        body = {
            "systemInstruction": {"parts": [{"text": request.system}]},
            "contents": [
                {
                    "role": "user" if turn.author == "user" else "model",
                    "parts": [{"text": turn.text}],
                }
                for turn in request.turns
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": request.schema,
                "maxOutputTokens": request.max_output_tokens,
            },
        }
        payload = self._post(f"/models/{self.name}:generateContent", body)
        counted = payload.get("usageMetadata") or {}
        usage = Usage(
            counted.get("promptTokenCount") or 0,
            (counted.get("candidatesTokenCount") or 0) + (counted.get("thoughtsTokenCount") or 0),
        )
        if (payload.get("promptFeedback") or {}).get("blockReason"):
            raise ModelRefused("prompt blocked", usage)
        candidates = payload.get("candidates") or []
        if not candidates:
            raise BadModelReply("no candidates", usage)
        reason = candidates[0].get("finishReason")
        if reason in _REFUSALS:
            raise ModelRefused(f"finished with {reason}", usage)
        if reason not in (None, "STOP"):
            raise BadModelReply(f"finished with {reason}", usage)
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise BadModelReply("the text is not json", usage) from exc
        if not isinstance(data, dict):
            raise BadModelReply("the json is not an object", usage)
        return JsonReply(data, usage)

    # this embedding model takes the purpose of a text as a prefix, not as a parameter
    def embed_query(self, text: str) -> EmbeddingReply:
        return self._embed([f"task: search result | query: {text}"])

    def embed_passages(self, passages: list[Passage]) -> EmbeddingReply:
        return self._embed([f"title: {p.title or 'none'} | text: {p.text}" for p in passages])

    def _embed(self, texts: list[str]) -> EmbeddingReply:
        if len(texts) > EMBEDDING_BATCH:
            raise ValueError(f"at most {EMBEDDING_BATCH} texts per request")
        payload = self._post(
            f"/models/{self.embedding_name}:batchEmbedContents",
            {
                "requests": [
                    {
                        "model": f"models/{self.embedding_name}",
                        "content": {"parts": [{"text": text}]},
                        "outputDimensionality": EMBEDDING_DIMENSIONS,
                    }
                    for text in texts
                ]
            },
        )
        vectors = [item.get("values") or [] for item in payload.get("embeddings") or []]
        if len(vectors) != len(texts) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
            raise BadModelReply("the vectors do not match the texts sent")
        return EmbeddingReply(vectors)
