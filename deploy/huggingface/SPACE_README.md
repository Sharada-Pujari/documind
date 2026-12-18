---
title: DocuMind AI
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
license: mit
short_description: Role-based RAG document assistant with cited answers
---

# DocuMind AI

A role-based (Admin / Employee) document research assistant. Admins upload and share company documents;
employees ask questions and get answers that cite the document and page, restricted to what they may read.

Source code and full documentation: the project's GitHub repository (`README.md`, `docs/DEPLOY.md`).

This Space needs its secrets set under **Settings -> Variables and secrets** (database, vector store, signing key,
LLM key). Without them the app does not start.
