"""Testes do endpoint público /health (GET e HEAD) e da trava de segurança em popular_teste.py."""

import importlib
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminHealth123!")
    monkeypatch.delenv("DATABASE_URL", raising=False)

    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    return database, main, TestClient(main.app)


def test_health_get_e_head_saudavel_sem_auth_nem_rate_limit(tmp_path, monkeypatch):
    database, _, client = _load_app(tmp_path, monkeypatch)

    r_get = client.get("/health")
    assert r_get.status_code == 200
    assert r_get.json() == {"status": "ok", "database": "ok"}
    assert r_get.headers.get("cache-control") == "no-store"
    assert r_get.headers.get("x-content-type-options") == "nosniff"
    assert r_get.headers.get("x-frame-options") == "DENY"

    r_head = client.head("/health")
    assert r_head.status_code == 200
    assert r_head.content == b""
    assert r_head.headers.get("cache-control") == "no-store"
    assert r_head.headers.get("content-type", "").startswith("application/json")

    # Probes periódicos repetidos não devem sofrer rate limit
    for _ in range(25):
        assert client.get("/health").status_code == 200
        assert client.head("/health").status_code == 200

    # Mesmo com versão de termos alterada (que exigiria aceite 428 em rotas autenticadas), /health segue 200
    with database.get_conn() as conn:
        conn.execute(
            "UPDATE app_settings SET value = '2099.1' WHERE key = 'active_terms_version'"
        )
    assert client.get("/health").status_code == 200
    assert client.head("/health").status_code == 200


def test_health_retorna_503_sem_vazar_segredos_quando_banco_falha(tmp_path, monkeypatch):
    database, _, client = _load_app(tmp_path, monkeypatch)

    secret_dsn = "postgresql://prod_user:SenhaUltraSecreta999@db.prod.internal:5432/escala_prod"

    def _broken_conn():
        raise RuntimeError(f"FATAL: password authentication failed for {secret_dsn}")

    monkeypatch.setattr(database, "get_conn", _broken_conn)

    r_get = client.get("/health")
    assert r_get.status_code == 503
    assert r_get.json() == {"status": "error", "database": "unavailable"}
    assert r_get.headers.get("cache-control") == "no-store"
    body = r_get.text
    for leaked in ("SenhaUltraSecreta999", "postgresql://", "db.prod.internal", "FATAL", "Traceback"):
        assert leaked not in body

    r_head = client.head("/health")
    assert r_head.status_code == 503
    assert r_head.content == b""
    assert r_head.headers.get("cache-control") == "no-store"


def test_health_retorna_503_quando_select_falha_ou_retorna_vazio(tmp_path, monkeypatch):
    database, _, client = _load_app(tmp_path, monkeypatch)

    class _FailingQueryConn:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            return None

        def execute(self, sql, params=None):
            raise sqlite3.OperationalError("database disk image is malformed")

        def close(self):
            pass

    monkeypatch.setattr(database, "get_conn", lambda: _FailingQueryConn())
    r1 = client.get("/health")
    assert r1.status_code == 503
    assert r1.json() == {"status": "error", "database": "unavailable"}
    assert "malformed" not in r1.text

    class _EmptyCursor:
        def fetchone(self):
            return None

        def close(self):
            pass

    class _EmptyResultConn:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            return None

        def execute(self, sql, params=None):
            return _EmptyCursor()

        def close(self):
            pass

    monkeypatch.setattr(database, "get_conn", lambda: _EmptyResultConn())
    r2 = client.get("/health")
    assert r2.status_code == 503
    assert r2.json() == {"status": "error", "database": "unavailable"}


def test_check_db_connection_compativel_com_postgres_wrapper(tmp_path, monkeypatch):
    database, _, _ = _load_app(tmp_path, monkeypatch)

    executed_sql: list[str] = []
    state = {"cursor_closed": False, "conn_closed": False, "committed": False}

    class _FakePgCursor:
        rowcount = 1

        def execute(self, sql, params=None):
            executed_sql.append(sql)

        def fetchone(self):
            return {"?column?": 1}

        def close(self):
            state["cursor_closed"] = True

    class _FakePgConn:
        def cursor(self, cursor_factory=None):
            return _FakePgCursor()

        def commit(self):
            state["committed"] = True

        def rollback(self):
            pass

        def close(self):
            state["conn_closed"] = True

    monkeypatch.setattr(
        database,
        "get_conn",
        lambda: database._PostgresConnectionWrapper(_FakePgConn()),
    )

    assert database.check_db_connection() is True
    assert executed_sql == ["SELECT 1"]
    assert state["cursor_closed"] is True
    assert state["committed"] is True
    assert state["conn_closed"] is True


def test_popular_teste_aborta_com_database_url_via_subprocesso_sem_tocar_banco(tmp_path):
    env = dict(os.environ)
    env["DATA_DIR"] = str(tmp_path)
    env["DATABASE_URL"] = "postgresql://prod_user:SegredoProd123@prod.db.internal:5432/escala"
    env.pop("ALLOW_DESTRUCTIVE_SEED", None)

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "popular_teste.py")],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert proc.returncode != 0
    assert "DATABASE_URL" in proc.stderr
    assert "Execução bloqueada por segurança" in proc.stderr
    assert "SegredoProd123" not in proc.stderr
    assert "prod.db.internal" not in proc.stderr
    assert not (tmp_path / "escala.db").exists()


def test_popular_teste_bloqueia_override_incompleto_sem_chamar_database(tmp_path, monkeypatch, capsys):
    import database
    import popular_teste

    called = {"init_db": 0, "get_conn": 0}

    def _forbid_init_db():
        called["init_db"] += 1
        raise AssertionError("init_db não deveria ser chamado quando bloqueado")

    def _forbid_get_conn():
        called["get_conn"] += 1
        raise AssertionError("get_conn não deveria ser chamado quando bloqueado")

    monkeypatch.setattr(database, "init_db", _forbid_init_db)
    monkeypatch.setattr(database, "get_conn", _forbid_get_conn)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")

    # Caso 1: sem flag e sem env var de override
    monkeypatch.delenv("ALLOW_DESTRUCTIVE_SEED", raising=False)
    assert popular_teste.main([]) != 0
    err1 = capsys.readouterr().err
    assert "DATABASE_URL" in err1

    # Caso 2: apenas flag --allow-database-url (sem env var)
    assert popular_teste.main(["--allow-database-url"]) != 0
    capsys.readouterr()

    # Caso 3: apenas env var correta (sem flag --allow-database-url)
    monkeypatch.setenv("ALLOW_DESTRUCTIVE_SEED", popular_teste.OVERRIDE_ENV_VALUE)
    assert popular_teste.main([]) != 0
    capsys.readouterr()

    # Caso 4: flag + env var com valor incorreto
    monkeypatch.setenv("ALLOW_DESTRUCTIVE_SEED", "true")
    assert popular_teste.main(["--allow-database-url"]) != 0
    capsys.readouterr()

    assert called == {"init_db": 0, "get_conn": 0}
    assert not (tmp_path / "escala.db").exists()


def test_popular_teste_guard_permite_local_sem_database_url_ou_override_explicito():
    import popular_teste

    # Sem DATABASE_URL (ou vazia/espaços): permitido para testes locais em SQLite
    popular_teste.check_database_url_safety(allow_database_url=False, env={})
    popular_teste.check_database_url_safety(allow_database_url=False, env={"DATABASE_URL": ""})
    popular_teste.check_database_url_safety(allow_database_url=False, env={"DATABASE_URL": "   "})

    # Com DATABASE_URL + dupla confirmação explícita (dev/homologação): permitido
    popular_teste.check_database_url_safety(
        allow_database_url=True,
        env={
            "DATABASE_URL": "postgresql://dev@localhost:5432/escala_dev",
            popular_teste.OVERRIDE_ENV_VAR: popular_teste.OVERRIDE_ENV_VALUE,
        },
    )

    # Qualquer outra combinação com DATABASE_URL definida: bloqueada
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        popular_teste.check_database_url_safety(
            allow_database_url=False,
            env={"DATABASE_URL": "sqlite:///outro.db"},
        )
