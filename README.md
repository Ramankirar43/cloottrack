# ReviewLens

## Run
1. Copy `.env.example` to `.env` and add `GROQ_API_KEY` or `OPENAI_API_KEY`.
2. Run `docker compose up --build`.
3. Open `http://localhost:3000`; API health is `http://localhost:8000/api/health`.

Ports use `WEB_PORT` and `API_PORT`. PostgreSQL data persists in `postgres_data`. Migrations run automatically. Worker startup requeues stale processing/failed batches, and re-import replaces the previous dataset.

## Product
Priya can identify themes, sub-themes, sentiment, and supporting reviews. City, platform, month, rating, and sub-theme filters support fast drill-down. Monthly review volume is the chosen feature because it exposes changes worth investigating. We left review editing out.

## Architecture
PostgreSQL stores `ImportBatch`, `Review`, and `ReviewLabel`. `/api/import` accepts a CSV and queues a background Django worker. `/api/export/labels.csv` returns 202 until labels complete. Dashboard and drill-down endpoints are `/api/dashboard` and `/api/reviews`; `/api/ask` provides database-computed counts and evidence.

Groq and OpenAI are configured from environment variables. The app remains usable without a key and shows a clear configuration message.

## Validation
- 8 Django tests passed.
- React production build passed.
- Docker could not be launched in this environment because Docker is unavailable.

After importing the supplied CSV:
```bash
curl -s http://localhost:8000/api/export/labels.csv > my_labels.csv
python3 ../check_labels.py my_labels.csv
```

## AI tools
Used GitHub Copilot for implementation planning, Docker setup, code changes, tests, and documentation.

## Next
Add provider fallback, ask-question caching, and month-over-month comparison.
