"""Evaluation of the RAG pipeline: retrieval metrics, the evidence gate, and (with a real model) answer quality.

Every number reported by this package is computed from an actual run against the caller's documents.
Nothing is estimated, defaulted or hard-coded; a metric that cannot be computed is reported as not
computed, with the reason.
"""
