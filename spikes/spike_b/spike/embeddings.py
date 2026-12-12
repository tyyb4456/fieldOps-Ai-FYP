"""gemini-embedding-2 as a LangChain Embeddings, following Google's guidance for this model:
- no task_type; asymmetric retrieval via text prefixes
  query:    "task: search result | query: {q}"
  document: "title: {title} | text: {content}"
- one types.Content per text (a bare list of strings is aggregated into ONE vector by this model)
- output_dimensionality=768 (auto-renormalised by the model)
Adds an on-disk cache (sha256 of model|dims|prefixed text) so re-runs cost nothing, and counts tokens sent.
The API key is passed to the client and never printed or logged.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time

from langchain_core.embeddings import Embeddings

from spike.config import CACHE, EMBED_BACKEND, EMBED_DIMS, GEMINI_MODEL, LOCAL_MODEL, google_api_key

def doc_prefix(title: str, text: str) -> str:
    return f"title: {title or 'none'} | text: {text}"


def query_prefix(q: str) -> str:
    return f"task: search result | query: {q}"


class _Cache:
    def __init__(self) -> None:
        CACHE.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(CACHE / "embeddings.sqlite", check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS e (k TEXT PRIMARY KEY, v TEXT)")
        self._lock = threading.Lock()

    def get(self, k: str):
        with self._lock:
            row = self._db.execute("SELECT v FROM e WHERE k=?", (k,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, items: list[tuple[str, list[float]]]) -> None:
        with self._lock:
            self._db.executemany("INSERT OR REPLACE INTO e VALUES (?,?)", [(k, json.dumps(v)) for k, v in items])
            self._db.commit()


class GeminiEmbeddings(Embeddings):
    def __init__(self, model: str = GEMINI_MODEL, dims: int = EMBED_DIMS, use_prefixes: bool = True,
                 batch_size: int = 50, offline: bool = False) -> None:
        self.model, self.dims, self.use_prefixes, self.batch_size = model, dims, use_prefixes, batch_size
        self.offline = offline  # True: fail instead of calling the API on a cache miss
        self.cache = _Cache()
        self.api_calls = 0
        self.texts_sent = 0
        self.chars_sent = 0
        self._client = None

    @property
    def client(self):
        if self._client is None:
            from google import genai

            self._client = genai.Client(api_key=google_api_key())
        return self._client

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self.model}|{self.dims}|{text}".encode()).hexdigest()

    def _embed(self, texts: list[str]) -> list[list[float]]:
        from google.genai import types

        keys = [self._key(t) for t in texts]
        out: list[list[float] | None] = [self.cache.get(k) for k in keys]
        missing = [i for i, v in enumerate(out) if v is None]
        if missing and self.offline:
            raise RuntimeError(f"offline mode: {len(missing)} texts not in embedding cache")
        for s in range(0, len(missing), self.batch_size):
            idx = missing[s : s + self.batch_size]
            contents = [types.Content(parts=[types.Part(text=texts[i])]) for i in idx]
            for attempt in range(6):
                try:
                    res = self.client.models.embed_content(
                        model=self.model, contents=contents,
                        config=types.EmbedContentConfig(output_dimensionality=self.dims),
                    )
                    break
                except Exception as e:  # noqa: BLE001 - rate limits: back off and retry
                    if attempt == 5 or "429" not in str(e) and "RESOURCE_EXHAUSTED" not in str(e) \
                            and "503" not in str(e):
                        raise
                    time.sleep(min(60, 5 * 2**attempt))
            vecs = [list(e.values) for e in res.embeddings]
            if len(vecs) != len(idx):
                raise RuntimeError(f"expected {len(idx)} embeddings, got {len(vecs)}")
            self.api_calls += 1
            self.texts_sent += len(idx)
            self.chars_sent += sum(len(texts[i]) for i in idx)
            self.cache.put([(keys[i], v) for i, v in zip(idx, vecs)])
            for i, v in zip(idx, vecs):
                out[i] = v
        return out  # type: ignore[return-value]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        # Chunk content already starts with a compact context line (title, model, section; Doc 07 §8.4),
        # so the Google "title:" field is left as "none".
        return self._embed([doc_prefix("", t) if self.use_prefixes else t for t in texts])

    def embed_query(self, text: str) -> list[float]:
        return self._embed([query_prefix(text) if self.use_prefixes else text])[0]

    def count_tokens(self, texts: list[str]) -> int:
        """Exact token count via the API's count_tokens (free), sampled for speed by the caller."""
        res = self.client.models.count_tokens(model=self.model, contents=texts)
        return res.total_tokens


class LocalEmbeddings(Embeddings):
    """Free stand-in for gemini-embedding-2: bge-small-en-v1.5 via ONNX Runtime on CPU (512-token input).
    384 dims, zero-padded to 768 so the table is unchanged (padding does not change cosine similarity).
    bge-base was tried first: ~2 s per chunk on the spike laptop, against ~0.33 s. Nothing leaves the machine."""

    QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

    def __init__(self, model: str = LOCAL_MODEL) -> None:
        self.model, self.dims = model, EMBED_DIMS
        self.cache = _Cache()
        self.api_calls = self.texts_sent = self.chars_sent = 0
        self._st = None

    def _embed(self, texts: list[str]) -> list[list[float]]:
        keys = [hashlib.sha256(f"{self.model}|{self.dims}|{t}".encode()).hexdigest() for t in texts]
        out = [self.cache.get(k) for k in keys]
        miss = [i for i, v in enumerate(out) if v is None]
        if miss:
            miss.sort(key=lambda i: len(texts[i]))  # similar lengths per batch: less padding
            vecs = []
            for k in range(0, len(miss), 16):
                vecs += self._encode([texts[i] for i in miss[k : k + 16]])
            self.texts_sent += len(miss)
            self.chars_sent += sum(len(texts[i]) for i in miss)
            self.cache.put([(keys[i], v) for i, v in zip(miss, vecs)])
            for i, v in zip(miss, vecs):
                out[i] = v
        return out

    def _encode(self, texts: list[str]) -> list[list[float]]:
        import numpy as np

        if self._st is None:
            import onnxruntime as ort
            from huggingface_hub import hf_hub_download
            from transformers import AutoTokenizer

            path = hf_hub_download("Xenova/bge-small-en-v1.5", "onnx/model.onnx")  # ONNX export of LOCAL_MODEL
            self._st = (AutoTokenizer.from_pretrained(self.model),
                        ort.InferenceSession(path, providers=["CPUExecutionProvider"]))
        tok, sess = self._st
        batch = tok(texts, padding=True, truncation=True, max_length=512, return_tensors="np")
        names = {i.name for i in sess.get_inputs()}
        cls = sess.run(None, {k: v.astype("int64") for k, v in batch.items() if k in names})[0][:, 0]
        cls = cls / np.linalg.norm(cls, axis=1, keepdims=True)
        return np.pad(cls, ((0, 0), (0, self.dims - cls.shape[1]))).astype(float).tolist()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._embed([self.QUERY_INSTRUCTION + text])[0]


def default_embeddings() -> Embeddings:
    return GeminiEmbeddings() if EMBED_BACKEND == "gemini" else LocalEmbeddings()
