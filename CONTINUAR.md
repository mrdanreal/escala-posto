# Continuar — Escala Legal (9 dez 2026)

Pasta: `C:\escala-posto`. Ainda não é repositório git. Não houve commit.

## Já feito

App completo: `solver.py` (OR-Tools, CLT 5x2), `database.py` (SQLite), `main.py` (FastAPI, login, postos), `static/index.html`. Contexto das regras em `.cursorrules/Markdown.txt`.

Deploy preparado nesta sessão:

- `.gitignore` — `.venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `escala.db`, `.secret_key`
- `pytest.ini` — `testpaths = tests`, `pythonpath = .`
- `railway.json` — Railpack, `python -m uvicorn main:app --host 0.0.0.0 --port $PORT`, healthcheck `/`, restart `ON_FAILURE`
- `.python-version` — `3.12`
- Apagados os arquivos vazios do pip: `-r`, `0.115.0`, `0.32.0`, `2.9.0`, `9.11.4210`

Testes: 9 passed (`.venv\Scripts\python.exe -m pytest -v`). Na primeira tentativa os 3 de `tests/test_api.py` falharam com `PermissionError` em `C:\Users\marce\AppData\Local\Temp\pytest-of-marce`. A repetição que passou usou `--basetemp .pytest-tmp -p no:cacheprovider`. Esse diretório temporário já foi apagado.

## Próximo passo (não feito)

Publicar no Railway, no painel:

- Volume montado em `/data`
- `DATA_DIR=/data`
- `APP_SECRET` longo e aleatório
- `ADMIN_INITIAL_PASSWORD` diferente de `admin123`

Sem o volume, o SQLite se perde a cada deploy. Sem senha inicial própria, o admin nasce como `admin` / `admin123` e `must_change_password` fica ligado.

Local: `iniciar.bat` abre `http://127.0.0.1:8000`. Não usar `popular_teste.py` em produção. Não versionar `escala.db` nem `.secret_key`.
