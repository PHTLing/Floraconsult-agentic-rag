from __future__ import annotations

import chromadb
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings
from fastembed import TextEmbedding

from backend.core.config import settings
from backend.core.logging import logger


class CPUFastEmbedFunction(EmbeddingFunction[Documents]):
    """Chạy embedding hoàn toàn trên CPU qua ONNX Runtime, giữ 100% VRAM cho LLM."""

    def __init__(self, model_name: str):
        self.model_name = model_name
        self._model: TextEmbedding | None = None

    @staticmethod
    def name() -> str:
        return "cpu_fastembed"

    def get_config(self) -> dict:
        return {"model_name": self.model_name}

    @staticmethod
    def build_from_config(config: dict) -> CPUFastEmbedFunction:
        return CPUFastEmbedFunction(model_name=config["model_name"])

    @property
    def model(self) -> TextEmbedding:
        if self._model is None:
            logger.info(f"Loading CPU ONNX embedding model: {self.model_name}")
            self._model = TextEmbedding(model_name=self.model_name)
        return self._model

    def _use_e5_prefix(self) -> bool:
        return "e5" in self.model_name.lower()

    def __call__(self, input: Documents) -> Embeddings:
        if self._use_e5_prefix():
            texts = [
                t if t.startswith(("query: ", "passage: ")) else f"passage: {t}"
                for t in input
            ]
        else:
            texts = list(input)
        vectors = list(self.model.embed(texts))
        return [vec.tolist() for vec in vectors]

    def embed_query(self, text: str) -> list[float]:
        query_text = (
            text
            if (not self._use_e5_prefix() or text.startswith("query: "))
            else f"query: {text}"
        )
        vec = next(self.model.embed([query_text]))
        return vec.tolist()

class VectorStoreManager:
    def __init__(self) -> None:
        self._client: chromadb.PersistentClient | None = None
        self._emb_fn: CPUFastEmbedFunction | None = None
        self._collection = None

    @property
    def emb_fn(self) -> CPUFastEmbedFunction:
        if self._emb_fn is None:
            self._emb_fn = CPUFastEmbedFunction(settings.embed_model)
        return self._emb_fn

    def get_collection(self, reset: bool = False):
        settings.ensure_directories()
        if self._client is None:
            self._client = chromadb.PersistentClient(path=str(settings.chroma_dir))

        if reset:
            try:
                self._client.delete_collection(settings.chroma_collection)
            except Exception:
                pass
            self._collection = None

        if self._collection is None:
            self._collection = self._client.get_or_create_collection(
                name=settings.chroma_collection,
                embedding_function=self.emb_fn,
                metadata={"hnsw:space": "cosine"},
            )
        return self._collection

    def query(
        self,
        query_text: str,
        where: dict | None = None,
        n_results: int = 10,
    ) -> list[dict]:
        collection = self.get_collection(reset=False)
        query_vec = self.emb_fn.embed_query(query_text)
        res = collection.query(
            query_embeddings=[query_vec],
            where=where,
            n_results=n_results,
            include=["metadatas", "distances"],
        )
        ids = res.get("ids", [[]])[0]
        metas = res.get("metadatas", [[]])[0]
        dists = res.get("distances", [[]])[0]

        return [
            {
                "id": str(fid),
                "distance": float(dist),
                "metadata": meta or {},
            }
            for fid, meta, dist in zip(ids, metas, dists)
        ]


vector_store = VectorStoreManager()