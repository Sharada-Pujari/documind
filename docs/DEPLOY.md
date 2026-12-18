# Running DocuMind with real answers, and deploying it for free

Where secrets go, in one sentence: **in environment variables, never in the repository.** Locally that is the
git-ignored `.env` file; on a host it is the "secrets" page of that host.

## 1. Real answers locally with Ollama (verified)

Ollama runs a model on your own machine, so there is no key and no cost.

```powershell
ollama pull llama3.2          # once (2 GB)
```

Put this in your `.env` (copy of `.env.example`):

```
LLM_PROVIDER=openai
LLM_MODEL=llama3.2
LLM_BASE_URL=http://127.0.0.1:11434     # NO trailing /v1: the app adds /v1/chat/completions itself
LLM_API_KEY=ollama                       # Ollama ignores it, the app wants a non-empty value
LLM_TIMEOUT_SECONDS=180                  # a 3B model on a CPU needs 50-100 s per answer
```

If the backend runs in Docker Compose instead, use `LLM_BASE_URL=http://host.docker.internal:11434`.

What was observed with `llama3.2` (3B) on a CPU laptop, against the sample HR documents: grounded, correctly cited
answers ("24 days", from the 2024 policy rather than the 2023 one); an on-topic question the documents do not answer
("Who is the CEO?") was declined by the model (`model_declined`); an off-topic one was refused by the evidence gate before
any model call. Each answer took 47-100 s, so this is a demonstration of correctness, not of speed. A 3B model also
makes mistakes (one carry-over answer omitted the cap); the evaluation page measures faithfulness if you want numbers.

## 2. Free hosted LLM (where the key goes)

| Provider | `.env` / host variables | Key from |
|---|---|---|
| Google Gemini (free tier) | `LLM_PROVIDER=gemini`, `LLM_MODEL=gemini-2.0-flash`, `LLM_API_KEY=<key>` | aistudio.google.com |
| Groq (free tier, OpenAI-compatible) | `LLM_PROVIDER=openai`, `LLM_BASE_URL=https://api.groq.com/openai`, `LLM_MODEL=llama-3.1-8b-instant`, `LLM_API_KEY=<key>` | console.groq.com |

**Not verified:** neither hosted provider has been called from this code (no key was available while building it);
only the Ollama route above has been seen working. Both use the code paths that are unit-tested against mocked
servers. Treat the first real call as a test.

## 3. Free deployment: Hugging Face Space + Neon + Qdrant Cloud

All three advertise free tiers. I could not check their current limits or sign-up requirements from here, so read
their pricing pages before relying on them.

| Piece | Service | Why |
|---|---|---|
| App (API + UI in one container) | Hugging Face **Docker Space**, CPU basic (2 vCPU, 16 GB RAM) | The app loads two small ML models and PyTorch; most free web hosts offer 512 MB. |
| PostgreSQL | Neon free project | Users, documents, chunks, conversations, audit log. |
| Vector store | Qdrant Cloud free cluster (1 GB) | Embeddings. |

### Steps

1. **Neon**: create a project, copy the connection string, and change its scheme to `postgresql+psycopg://`
   (keep `?sslmode=require`). That is your `DATABASE_URL`.
2. **Qdrant Cloud**: create a free cluster; note its URL (`https://<id>.<region>.cloud.qdrant.io:6333`) and create an API key.
3. **Hugging Face**: create a token with *write* access (Settings -> Access Tokens) and create a **Space**
   (SDK: Docker, blank, hardware: CPU basic, visibility: public or private).
4. **Space settings -> Variables and secrets.** Secrets: `APP_SECRET_KEY`
   (`python -c "import secrets; print(secrets.token_urlsafe(48))"`), `DATABASE_URL`, `QDRANT_URL`, `QDRANT_API_KEY`,
   `LLM_API_KEY`. Variables: `ALLOW_REGISTRATION=false`, plus `LLM_PROVIDER`, `LLM_MODEL`, `LLM_BASE_URL` from section 2.
   The app refuses to start in production with a missing or placeholder `APP_SECRET_KEY`, by design.
5. **Publish** (this exports only git-tracked files, so `.env` can never be uploaded):
   ```powershell
   $env:HF_TOKEN = "<your write token>"
   .\deploy\huggingface\publish.ps1 -Space "your-hf-username/your-space-name"
   ```
   The first build downloads PyTorch and the models and takes several minutes (watch the Space's Logs tab).
6. **Create the first admin.** A Space has no shell, so run the command from your machine against the hosted
   database (the container applies migrations on every start; if you run this first, apply them yourself):
   ```powershell
   cd backend
   $env:DATABASE_URL = "<the same Neon URL>"
   $env:ADMIN_PASSWORD = "<a long password, 12+ characters>"
   .\.venv\Scripts\python.exe -m alembic upgrade head
   .\.venv\Scripts\python.exe -m scripts.create_admin --email you@example.com --name "Your Name"
   ```
7. Open the Space URL (`https://<user>-<space>.hf.space`), sign in as the admin, upload documents, create
   employees, share documents with them.

### Build and run the same image locally

```powershell
docker build -f deploy/huggingface/Dockerfile -t documind .
docker run --rm -p 7860:7860 -e APP_SECRET_KEY=<long random> -e DATABASE_URL=<...> -e QDRANT_URL=<...> documind
```

### Limits of the free setup (so nobody is surprised)

- **Uploaded files are not kept across restarts.** The Space's disk is ephemeral. Indexed content (chunks in Postgres,
  vectors in Qdrant) survives, so questions keep working, but **Reprocess** needs the original file: re-upload it.
- The Space **sleeps after inactivity** and takes a minute to wake; free tiers can also change or end.
- **Rate limits are keyed on the proxy's address** (`TRUST_PROXY_HEADERS` stays `false` because the proxy's
  header handling is not under our control), so the login limit of 10/minute is shared by everybody on the Space.
- The answer cache and rate limiter are in-process (single container: fine).
- Anything uploaded to a **public** Space's database is only as private as your access controls: the repository being
  public does not expose data, but a leaked `DATABASE_URL` or Qdrant key would. Keep the secrets in the host's secret store.
- **Verified locally:** the image builds, starts, applies migrations against a fresh PostgreSQL, reaches Qdrant,
  serves the UI with the strict CSP, and an end-to-end run worked inside it: create admin, upload a PDF (indexed with
  the baked-in models), create an employee, employee gets 403 on admin APIs, employee gets a cited answer from a real
  local model (Ollama).
- **Not verified:** the actual Hugging Face, Neon and Qdrant Cloud deployment (it needs your accounts and tokens),
  Neon's `sslmode=require` URL with this driver, and Qdrant Cloud's API-key mode.
