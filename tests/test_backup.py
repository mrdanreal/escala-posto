import hashlib
import http.server
import json
import threading
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts.backup_r2 import (
    BackupError,
    R2Client,
    R2Config,
    build_sigv4_headers,
    decrypt_file,
    download_and_decrypt_backup,
    encrypt_file,
    hmac_sha256_file,
    meta_key_for_backup,
    parse_backup_timestamp,
    parse_postgres_url,
    select_keys_to_prune,
    sha256_file,
    validate_encryption_key,
)


def test_parse_postgres_url_valida_e_decodifica_credenciais():
    pg = parse_postgres_url("postgres://u%401:p%2F%40ss@proxy.rlwy.net:54321/railway?sslmode=require")
    assert pg.host == "proxy.rlwy.net"
    assert pg.port == "54321"
    assert pg.user == "u@1"
    assert pg.password == "p/@ss"
    assert pg.database == "railway"
    assert pg.sslmode == "require"


def test_parse_postgres_url_rejeita_host_interno_railway_por_padrao():
    with pytest.raises(BackupError, match="railway.internal"):
        parse_postgres_url("postgresql://postgres:secret@postgres.railway.internal:5432/railway")

    pg = parse_postgres_url(
        "postgresql://postgres:secret@postgres.railway.internal:5432/railway",
        allow_internal=True,
    )
    assert pg.host == "postgres.railway.internal"
    assert pg.sslmode == "prefer"


def test_parse_postgres_url_rejeita_esquema_invalido():
    with pytest.raises(BackupError):
        parse_postgres_url("sqlite:///escala.db")


def test_criptografia_roundtrip_e_deteccao_de_adulteracao(tmp_path: Path):
    key = "chave-forte-de-teste-com-mais-de-24-caracteres"
    src = tmp_path / "original.dump"
    enc = tmp_path / "original.dump.enc"
    dec = tmp_path / "restored.dump"
    payload = b"PGDMP\x01\x0e\x00conteudo-binario-simulado-" * 50
    src.write_bytes(payload)

    encrypt_file(src, enc, key)
    assert enc.read_bytes() != payload

    mac_before = hmac_sha256_file(enc, key)
    decrypt_file(enc, dec, key)
    assert dec.read_bytes() == payload
    assert sha256_file(dec) == sha256_file(src)

    # Chave errada falha na descriptografia e diverge no HMAC
    wrong_key = "outra-chave-completamente-diferente-24chars"
    assert hmac_sha256_file(enc, wrong_key) != mac_before
    with pytest.raises(BackupError):
        decrypt_file(enc, tmp_path / "wrong.dump", wrong_key)

    # Chave curta é rejeitada
    with pytest.raises(BackupError):
        validate_encryption_key("curta")


def test_sigv4_headers_deterministico_e_ordena_query():
    now = datetime(2026, 12, 13, 18, 0, 0, tzinfo=timezone.utc)
    url1, h1 = build_sigv4_headers(
        method="GET",
        endpoint="https://acc123.r2.cloudflarestorage.com",
        path="/meu-bucket",
        query_params={"prefix": "backups/postgres/", "list-type": "2"},
        payload_sha256=R2Client.EMPTY_SHA256,
        access_key_id="AKIA_TEST",
        secret_access_key="SECRET_TEST",
        region="auto",
        now=now,
    )
    url2, h2 = build_sigv4_headers(
        method="GET",
        endpoint="https://acc123.r2.cloudflarestorage.com",
        path="/meu-bucket",
        query_params={"list-type": "2", "prefix": "backups/postgres/"},
        payload_sha256=R2Client.EMPTY_SHA256,
        access_key_id="AKIA_TEST",
        secret_access_key="SECRET_TEST",
        region="auto",
        now=now,
    )
    assert url1 == url2 == "https://acc123.r2.cloudflarestorage.com/meu-bucket?list-type=2&prefix=backups%2Fpostgres%2F"
    assert h1["Authorization"] == h2["Authorization"]
    assert "Credential=AKIA_TEST/20261213/auto/s3/aws4_request" in h1["Authorization"]


def test_retencao_respeita_janela_e_piso_min_keep():
    now = datetime(2026, 12, 13, 18, 0, 0, tzinfo=timezone.utc)
    objects = []
    # 10 backups espaçados de 10 dias (todos com .dump.enc e .meta.json)
    for idx in range(10):
        ts = now - timedelta(days=idx * 10)
        name = f"backups/postgres/escala-pg-{ts.strftime('%Y%m%d-%H%M%S')}Z"
        objects.append({"key": f"{name}.dump.enc", "size": 100})
        objects.append({"key": f"{name}.meta.json", "size": 50})

    # Com retenção de 30 dias e min_keep=8, mantém os 8 mais recentes mesmo que 4..7 tenham >30 dias,
    # e remove apenas os 2 mais antigos (índices 8 e 9 -> 4 arquivos com .meta.json).
    pruned = select_keys_to_prune(objects, retention_days=30, min_keep=8, now=now)
    assert len(pruned) == 4
    expected_old_8 = (now - timedelta(days=80)).strftime("%Y%m%d-%H%M%S")
    expected_old_9 = (now - timedelta(days=90)).strftime("%Y%m%d-%H%M%S")
    assert any(expected_old_8 in k and k.endswith(".dump.enc") for k in pruned)
    assert any(expected_old_8 in k and k.endswith(".meta.json") for k in pruned)
    assert any(expected_old_9 in k and k.endswith(".dump.enc") for k in pruned)
    assert any(expected_old_9 in k and k.endswith(".meta.json") for k in pruned)


def test_parse_backup_timestamp_e_meta_key():
    key = "backups/postgres/escala-pg-20261213-180000Z.dump.enc"
    assert parse_backup_timestamp(key) == datetime(2026, 12, 13, 18, 0, 0, tzinfo=timezone.utc)
    assert meta_key_for_backup(key) == "backups/postgres/escala-pg-20261213-180000Z.meta.json"
    assert parse_backup_timestamp("backups/postgres/other.txt") is None


def test_r2_client_end_to_end_upload_list_download_e_hmac_tamper(tmp_path: Path):
    storage: dict[str, bytes] = {}
    auth_headers_seen: list[str] = []

    class MockS3Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_PUT(self):
            auth_headers_seen.append(self.headers.get("Authorization", ""))
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            key = urllib.parse.unquote(self.path.lstrip("/"))
            storage[key] = body
            self.send_response(200)
            self.end_headers()

        def do_GET(self):
            auth_headers_seen.append(self.headers.get("Authorization", ""))
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("list-type") == ["2"]:
                bucket = parsed.path.lstrip("/")
                prefix = qs.get("prefix", [""])[0]
                root = ET.Element("ListBucketResult", xmlns="http://s3.amazonaws.com/doc/2006-03-01/")
                ET.SubElement(root, "IsTruncated").text = "false"
                for full_key, data in sorted(storage.items()):
                    if full_key.startswith(bucket + "/"):
                        rel = full_key[len(bucket) + 1 :]
                        if rel.startswith(prefix):
                            c = ET.SubElement(root, "Contents")
                            ET.SubElement(c, "Key").text = rel
                            ET.SubElement(c, "Size").text = str(len(data))
                payload = ET.tostring(root, encoding="utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/xml")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            key = urllib.parse.unquote(parsed.path.lstrip("/"))
            if key not in storage:
                self.send_response(404)
                self.end_headers()
                return
            data = storage[key]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_DELETE(self):
            key = urllib.parse.unquote(self.path.lstrip("/"))
            storage.pop(key, None)
            self.send_response(204)
            self.end_headers()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockS3Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = R2Config(
            endpoint=f"http://127.0.0.1:{port}",
            bucket="escala-backups",
            access_key_id="TEST_AK",
            secret_access_key="TEST_SK",
            region="auto",
            prefix="backups/postgres",
        )
        client = R2Client(cfg)
        enc_key = "chave-secreta-super-segura-com-32-chars!"

        raw_dump = tmp_path / "source.dump"
        enc_dump = tmp_path / "source.dump.enc"
        raw_bytes = b"PGDMP-fake-postgres-archive-" * 20
        raw_dump.write_bytes(raw_bytes)
        encrypt_file(raw_dump, enc_dump, enc_key)

        dump_key = "backups/postgres/escala-pg-20261213-180000Z.dump.enc"
        meta_key = meta_key_for_backup(dump_key)
        meta = {
            "filename": "escala-pg-20261213-180000Z.dump.enc",
            "plaintext_sha256": sha256_file(raw_dump),
            "ciphertext_sha256": sha256_file(enc_dump),
            "ciphertext_hmac_sha256": hmac_sha256_file(enc_dump, enc_key),
        }
        client.put_file(dump_key, enc_dump)
        client.put_bytes(meta_key, json.dumps(meta).encode("utf-8"), content_type="application/json")

        listed = client.list_objects()
        assert {o["key"] for o in listed} == {dump_key, meta_key}
        assert all(h.startswith("AWS4-HMAC-SHA256 ") for h in auth_headers_seen)

        # Download + verificação HMAC + descriptografia + SHA-256
        out_dump = tmp_path / "downloaded.dump"
        downloaded_meta = download_and_decrypt_backup(client, enc_key, out_dump)
        assert downloaded_meta["filename"] == "escala-pg-20261213-180000Z.dump.enc"
        assert out_dump.read_bytes() == raw_bytes

        # Adulterar 1 byte no storage e atualizar só o ciphertext_sha256 -> HMAC DEVE pegar!
        tampered = bytearray(storage[f"escala-backups/{dump_key}"])
        tampered[-1] ^= 0xFF
        storage[f"escala-backups/{dump_key}"] = bytes(tampered)
        meta["ciphertext_sha256"] = hashlib.sha256(bytes(tampered)).hexdigest()
        storage[f"escala-backups/{meta_key}"] = json.dumps(meta).encode("utf-8")

        with pytest.raises(BackupError, match="HMAC"):
            download_and_decrypt_backup(client, enc_key, tmp_path / "bad.dump")

        client.delete_object(dump_key)
        assert len(client.list_objects()) == 1
    finally:
        server.shutdown()
        server.server_close()
