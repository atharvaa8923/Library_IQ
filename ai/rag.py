"""Retrieval-augmented generation over library documents stored in MongoDB.

Corpus  : knowledge_docs (policies, procedures, FAQs) + member feedback comments
Index   : documents are chunked and embedded with a local Ollama embedding model
          (nomic-embed-text); vectors are stored in MongoDB collection `kb_chunks`.
Search  : hybrid - embedding similarity and TF-IDF keyword ranking are combined with
          reciprocal-rank fusion. If embeddings are unavailable, TF-IDF alone is used.
Answer  : Llama answers only from retrieved chunks and cites [doc_id] sources.

Usage:  python -m ai.rag --index        # (re)build the vector index
        python -m ai.rag "How much is the overdue fine for teens?"
"""
from __future__ import annotations

import argparse
import os
import re
from dataclasses import dataclass

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

import config
from ai import llm
from etl.transform import normalize_branch_code

log = config.get_logger("rag")
CHUNK_WORDS, OVERLAP = 120, 30
MIN_DENSE = float(os.getenv("RAG_MIN_DENSE", "0.35"))   # cosine floor for embedding hits; calibrate per model


def chunk_text(text: str, size: int = CHUNK_WORDS, overlap: int = OVERLAP) -> list[str]:
    """Paragraph-aware chunking: pack paragraphs up to `size` words, split long ones with overlap."""
    chunks, cur = [], []
    for para in [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]:
        words = para.split()
        if len(cur) + len(words) <= size:
            cur += words
            continue
        if cur:
            chunks.append(" ".join(cur))
            cur = []
        while len(words) > size:
            chunks.append(" ".join(words[:size]))
            words = words[size - overlap:]
        cur = words
    if cur:
        chunks.append(" ".join(cur))
    return chunks


def build_corpus(db) -> list[dict]:
    rows = []
    for d in db.knowledge_docs.find({}, {"_id": 0}):
        for i, c in enumerate(chunk_text(d["body"])):
            rows.append({"chunk_id": f"{d['doc_id']}#{i}", "doc_id": d["doc_id"], "title": d["title"],
                         "source": "knowledge_docs", "doc_type": d["doc_type"], "text": f"{d['title']}. {c}"})
    # Feedback: group comments per branch & topic so the assistant can summarise "what members say"
    pipeline = [{"$group": {"_id": {"b": "$branch_code", "t": "$topic"}, "texts": {"$addToSet": "$text"},
                            "n": {"$sum": 1}}}]
    merged: dict[tuple, dict] = {}                 # raw codes (br-003, Br3...) merge after normalisation
    for g in db.feedback.aggregate(pipeline):
        key = (normalize_branch_code(g["_id"]["b"]) or str(g["_id"]["b"]), g["_id"]["t"])
        m = merged.setdefault(key, {"texts": set(), "n": 0})
        m["texts"].update(g["texts"])
        m["n"] += g["n"]
    for (b, topic), m in sorted(merged.items()):
        rows.append({"chunk_id": f"FB-{b}-{topic}", "doc_id": f"FEEDBACK-{b}",
                     "title": f"Member feedback {b} / {topic}", "source": "feedback", "doc_type": "feedback",
                     "text": f"Member feedback complaints and praise for branch {b} about {topic.replace('_', ' ')} "
                             f"({m['n']} comments): " + " | ".join(sorted(m["texts"]))})
    return rows


def build_index() -> dict:
    db = config.mongo_db()
    rows = build_corpus(db)
    method = "tfidf"
    try:
        vecs = []
        for i in range(0, len(rows), 32):
            vecs += llm.embed([_doc_prefix() + r["text"] for r in rows[i:i + 32]])
        for r, v in zip(rows, vecs):
            r["embedding"] = v
        method = f"ollama:{config.EMBED_MODEL}"
    except llm.LLMUnavailable as e:
        log.warning("Embeddings unavailable, falling back to TF-IDF retrieval: %s", e)
    db.kb_chunks.drop()
    db.kb_chunks.insert_many([dict(r, method=method) for r in rows])
    db.kb_chunks.create_index("doc_id")
    db.kb_chunks.create_index("source")
    _Retriever.cache = None
    log.info("Indexed %d chunks using %s", len(rows), method)
    return {"chunks": len(rows), "method": method}


def _doc_prefix() -> str:        # nomic-embed-text is trained with task prefixes
    return "search_document: " if "nomic" in config.EMBED_MODEL else ""


def _query_prefix() -> str:
    return "search_query: " if "nomic" in config.EMBED_MODEL else ""


@dataclass
class Hit:
    chunk_id: str
    doc_id: str
    title: str
    source: str
    text: str
    score: float


class _Retriever:
    cache = None

    def __init__(self):
        db = config.mongo_db()
        self.rows = list(db.kb_chunks.find({}, {"_id": 0}))
        if not self.rows:
            build_index()
            self.rows = list(db.kb_chunks.find({}, {"_id": 0}))
        self.dense = all("embedding" in r for r in self.rows)
        if self.dense:
            m = np.array([r["embedding"] for r in self.rows], dtype=np.float32)
            self.matrix = m / np.linalg.norm(m, axis=1, keepdims=True)
        self._tfidf = None

    def _sparse(self):
        """TF-IDF index, built lazily; used when no embeddings exist or the embedding call fails."""
        if self._tfidf is None:
            vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True)
            self._tfidf = (vec, vec.fit_transform([r["text"] for r in self.rows]))
        return self._tfidf

    @classmethod
    def get(cls):
        if cls.cache is None:
            cls.cache = cls()
        return cls.cache

    def search(self, query: str, k: int, source: str | None) -> list[Hit]:
        vec, mat = self._sparse()
        sparse = (mat @ vec.transform([query]).T).toarray().ravel()
        dense = None
        if self.dense:
            try:
                q = np.array(llm.embed([_query_prefix() + query])[0], dtype=np.float32)
                if q.shape[0] == self.matrix.shape[1]:
                    dense = self.matrix @ (q / np.linalg.norm(q))
                else:
                    log.warning("Embedding size changed (model switched?) - run: python -m ai.rag --index")
            except llm.LLMUnavailable as e:
                log.warning("Query embedding failed, using TF-IDF only: %s", e)
        if dense is None:
            sims = sparse
        else:
            # Hybrid retrieval: reciprocal-rank fusion of semantic (embedding) and keyword (TF-IDF) rankings
            rank = lambda v: np.argsort(np.argsort(-v))
            sims = 1 / (60 + rank(dense)) + 1 / (60 + rank(sparse))
        order = np.argsort(-sims)
        hits = []
        for i in order:
            r = self.rows[i]
            if source and r["source"] != source:
                continue
            # Relevance gate on the *raw* similarities (fused RRF scores are rank-based, not similarities).
            # Keyword scores of answerable and off-topic questions overlap (measured: answerable as low as
            # 0.04; "orbital period of Neptune" 0.09 via "loan period"), so the keyword gate only requires
            # some overlap. Off-topic questions that share a word are handled by the grounded prompt.
            relevant = sparse[i] > 0 or (dense is not None and dense[i] >= MIN_DENSE)
            if not np.isfinite(sims[i]) or not relevant:
                continue
            hits.append(Hit(r["chunk_id"], r["doc_id"], r["title"], r["source"], r["text"], float(sims[i])))
            if len(hits) == k:
                break
        return hits


FEEDBACK_WORDS = re.compile(r"\b(feedback|complain\w*|complaint\w*|say|said|saying|think|opinion\w*|"
                            r"review\w*|comment\w*|unhappy|happy|satisf\w*|praise\w*|frustrat\w*)\b", re.I)


def retrieve(query: str, k: int = 5, source: str | None = None) -> list[Hit]:
    """source=None routes automatically: opinion questions favour member feedback, everything else
    favours policies (feedback chunks share everyday words like 'fines' or 'books' and would crowd them out)."""
    r = _Retriever.get()
    if source:
        return r.search(query, k, source)
    primary, secondary = ("feedback", "knowledge_docs") if FEEDBACK_WORDS.search(query) else \
        ("knowledge_docs", "feedback")
    n_primary = max(1, k - 2)
    return r.search(query, n_primary, primary) + r.search(query, k - n_primary, secondary)


SYSTEM = ("You are the library's knowledge assistant for staff and managers. Answer the question using ONLY the "
          "context passages provided. Cite sources in square brackets using their doc id, e.g. [POL-002]. "
          "If the context does not contain the answer, say you could not find it in the library documents. "
          "Be concise and specific (numbers, limits, time periods).")


def answer(question: str, k: int = 5, source: str | None = None) -> dict:
    hits = retrieve(question, k, source)
    if not hits:
        return {"answer": "I could not find supporting evidence in the library documents.", "sources": [], "cited": [], "grounded": False}
    context = "\n\n".join(f"[{h.doc_id}] {h.title}\n{h.text}" for h in hits)
    reply = llm.chat([{"role": "system", "content": SYSTEM},
                      {"role": "user", "content": f"Context:\n{context}\n\nQuestion: {question}"}],
                     temperature=0.1, max_tokens=450)
    retrieved = {h.doc_id for h in hits}
    mentioned = set(re.findall(r"\b((?:POL|FEEDBACK)-[A-Z0-9]+)\b", reply))   # [POL-002], (POL-002), POL-002
    cited = sorted(mentioned & retrieved)
    return {"answer": reply, "sources": [h.__dict__ for h in hits], "cited": cited,
            "grounded": bool(cited) and mentioned <= retrieved,
            "grounding_note": "Citation membership only; factual support requires human review."}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?")
    ap.add_argument("--index", action="store_true")
    a = ap.parse_args()
    if a.index:
        print(build_index())
    if a.question:
        r = answer(a.question)
        print(r["answer"], "\nSources:", [s["doc_id"] for s in r["sources"]])
