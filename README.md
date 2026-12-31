# PersonalAI

NAS-hosted personal assistant core with an optional Windows GPU worker. Existing web UI is out of scope.

## Quick start
Copy .env.example to .env and replace the token with a strong random secret.
Run `docker compose up -d --build` on NAS.
On Windows install Python 3.11+, run `pip install requests`, set PERSONALAI_URL and PERSONALAI_TOKEN, install/start Ollama and pull a model, then run `python worker.py`.

API: POST /tasks with {"prompt":"..."}; GET /tasks/{id}. All task endpoints require Authorization: Bearer TOKEN. Worker polls for jobs. Tasks survive restarts; expired leases can be reclaimed. Execution is at-least-once, not exactly-once.

Use HTTPS or a trusted VPN; do not expose the plain HTTP port publicly. Never commit secrets or personal data. This initial scaffold supports text generation only; memory, scheduling, cloud fallback and tool execution are future work.
