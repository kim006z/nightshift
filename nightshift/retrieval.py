"""BM25 retrieval over short documents (log lines, runbooks, past cases).

Small enough to read in one sitting, and deterministic, which matters because
the agent's evidence ids have to point at stable results.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

TOKEN = re.compile(r"[a-zA-Z0-9_.:\-]+")
STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "was",
    "were", "with", "at", "by", "from", "it", "this", "that", "be", "as", "we", "our",
}


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in TOKEN.findall(text or "") if t.lower() not in STOP]


@dataclass
class Document:
    doc_id: str
    text: str
    payload: dict


class BM25:
    def __init__(self, documents: list[Document], k1: float = 1.4, b: float = 0.72):
        self.documents = documents
        self.k1 = k1
        self.b = b
        self.tokens = [tokenize(d.text) for d in documents]
        self.lengths = [len(t) for t in self.tokens]
        self.avg_len = (sum(self.lengths) / len(self.lengths)) if self.lengths else 1.0
        self.freqs = [Counter(t) for t in self.tokens]
        df = Counter()
        for freq in self.freqs:
            for term in freq:
                df[term] += 1
        n = max(1, len(documents))
        self.idf = {term: math.log(1 + (n - count + 0.5) / (count + 0.5)) for term, count in df.items()}

    def search(self, query: str, k: int = 5) -> list[tuple[Document, float]]:
        terms = tokenize(query)
        if not terms:
            return []
        scored: list[tuple[Document, float]] = []
        for i, freq in enumerate(self.freqs):
            score = 0.0
            for term in terms:
                if term not in freq:
                    continue
                idf = self.idf.get(term, 0.0)
                tf = freq[term]
                denom = tf + self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg_len)
                score += idf * (tf * (self.k1 + 1)) / denom
            if score > 0:
                scored.append((self.documents[i], score))
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:k]
