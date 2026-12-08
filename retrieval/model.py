"""Lazy local CPU embedding model; no posting text leaves the process."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelSpec:
    name: str
    revision: str
    dimensions: int
    query_prefix: str
    passage_prefix: str
    load_path: str | None = None

    @property
    def model_id(self) -> str:
        return f"{self.name}@{self.revision}"


# A pinned Hub revision makes a later revision a new embedding namespace.
MODELS = {
    "bge-small": ModelSpec("BAAI/bge-small-en-v1.5", "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a", 384,
                           "Represent this sentence for searching relevant passages: ", ""),
    "e5-small": ModelSpec("intfloat/e5-small-v2", "ffb93f3bd4047442299a41ebb6fa998a38507c52",
                          384, "query: ", "passage: "),
}


def local_model_spec(path: str | Path, *, base: ModelSpec = MODELS["bge-small"]) -> ModelSpec:
    """Bind a locally saved encoder to a content-derived embedding namespace."""
    folder = Path(path).resolve()
    if not (folder / "modules.json").is_file():
        raise ValueError("Expected a saved Sentence Transformers model directory")
    digest = sha256()
    for file in sorted(item for item in folder.rglob("*") if item.is_file()):
        digest.update(file.relative_to(folder).as_posix().encode("utf-8"))
        with file.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    return ModelSpec("market-pulse/bge-small", digest.hexdigest(), base.dimensions,
                     base.query_prefix, base.passage_prefix, str(folder))


class LocalEmbedder:
    def __init__(self, spec: ModelSpec, *, local_files_only: bool = True):
        self.spec = spec
        self.local_files_only = local_files_only

    @cached_property
    def model(self):
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as error:
            raise RuntimeError("Install requirements-retrieval.txt in the offline worker") from error
        logger.info("Loading %s on CPU", self.spec.model_id)
        source = self.spec.load_path or self.spec.name
        options = {} if self.spec.load_path else {"revision": self.spec.revision}
        model = SentenceTransformer(
            source, device="cpu", trust_remote_code=False,
            local_files_only=self.local_files_only, **options,
        )
        model.max_seq_length = 512
        if model.get_sentence_embedding_dimension() != self.spec.dimensions:
            raise ValueError("Model dimension differs from the configured embedding schema")
        return model

    def encode(self, texts: list[str], *, query: bool = False, batch_size: int = 16) -> np.ndarray:
        if not texts:
            return np.empty((0, self.spec.dimensions), dtype=np.float32)
        prefix = self.spec.query_prefix if query else self.spec.passage_prefix
        vectors = self.model.encode(
            [prefix + text for text in texts], batch_size=batch_size,
            normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False,
        )
        array = np.asarray(vectors, dtype=np.float32)
        if array.shape != (len(texts), self.spec.dimensions) or not np.isfinite(array).all():
            raise ValueError("Embedding output is missing, nonfinite, or has the wrong shape")
        return array
