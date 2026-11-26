# AI-Powered Shipment Exception Agent

This project will help a dispatcher investigate late freight and record a decision on a proposed action. Step 0 provides the Python environment and settings loader. The [architecture and API contracts](docs/architecture.md) describe the planned service.

## Native setup

Run these commands from the repository root with Git and 64-bit Python 3.12 installed. The project records its Python minor version in `.python-version`. Use the same minor for CI and the SAP buildpack when those targets are added.

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

If the Windows launcher lists a provider-qualified Python 3.12 under `py -0p`, use that interpreter's full path to run `-m venv .venv`.

**macOS or Linux**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
test -e .env || cp .env.example .env
```

The template selects the deterministic fake provider and local SQLite. Both AI keys can stay blank. For authenticated HTTP operations, generate a token with the venv's Python and copy it into the private `.env` as `REVIEWER_API_KEY`.

```sh
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

## Settings and credentials

Process variables override the repository-root `.env`. Set `APP_ENV=cloud` in the platform environment to skip that file entirely.

| Setting | Purpose |
| --- | --- |
| `APP_ENV` | Use `local` on a laptop, `test` in tests and `cloud` on SAP BTP. |
| `LLM_PROVIDER`, `LLM_MODEL` | Use `fake` locally and in ordinary CI. For a live run, select `deepseek` or `openai` and enter the exact tool-capable model available in that account. |
| `DEEPSEEK_API_KEY`, `OPENAI_API_KEY` | Set the selected provider's key for live runs. Obtain it from [DeepSeek Platform](https://platform.deepseek.com/) or [OpenAI API keys](https://platform.openai.com/api-keys). |
| `REVIEWER_API_KEY`, `REVIEWER_ID` | Private operator token and the identity recorded on review. Use temporary credentials for CI and a separate token for SAP. |
| `DATABASE_URL` | The template uses `sqlite:///./data/shipments.db`. An external PostgreSQL service supplies a private `postgresql+psycopg` URL with the service's required TLS settings. |
| `VCAP_SERVICES` | Cloud Foundry supplies database bindings at runtime. The deployment milestone will select the named PostgreSQL binding and resolve its credentials. |

SAP deployment requires a Cloud Foundry endpoint, org, space, deployment role, app quota and a PostgreSQL service plan or reachable managed database. Supply provider and operator secrets through protected platform settings. Keep private values out of prompts, fixtures, manifests and logs.

## Verify Step 0

Using the venv interpreter (`.\.venv\Scripts\python.exe` or `.venv/bin/python`) in place of `python`, run the following from the repo root.

```sh
python -c "import platform, struct; print(platform.python_version(), struct.calcsize('P') * 8)"
python -c "from app.config import load_settings; s = load_settings(); print(s.app_env, s.llm_provider)"
git check-ignore .env
git check-ignore --no-index .env.example
```

Expect Python 3.12.x and 64 bits, then `local fake` with the template defaults. The first Git check prints `.env`. The second exits with status 1 and no output, so Git can track the template.
