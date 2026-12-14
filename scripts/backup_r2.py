#!/usr/bin/env python3
"""Rotina de backup criptografado (PostgreSQL -> Cloudflare R2 / S3) e restauração.

Projetado para atender RPO = 6h e RTO = 6h fora do Railway, sem dependências
extras além da biblioteca padrão do Python 3.12, `pg_dump`/`pg_restore` e `openssl`.
O subcomando `verify-db` usa `psycopg2` e `solver.compute_schedule_legal_hash`.

Segurança (repositório público / LGPD):
- Backups são criptografados com AES-256-CBC (PBKDF2 200k iterações) + HMAC-SHA256
  (Encrypt-then-MAC) antes do envio ao bucket privado.
- Segredos nunca entram em argumentos de linha de comando (`argv`) nem em logs.
- Logs nunca imprimem dados pessoais, URLs de banco, credenciais ou conteúdo de linhas.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

BACKUP_FILE_RE = re.compile(r"(?:^|/)escala-pg-(\d{8}-\d{6})Z\.dump\.enc$")
BACKUP_USER_AGENT = "escala-posto-backup/1.0"
MAX_ERROR_BODY_BYTES = 16_384
S3_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
CLOUDFLARE_WAF_MARKERS = (
    "cloudflare",
    "cf-ray",
    "cf-error",
    "__cf_chl",
    "cf_chl_",
    "attention required!",
    "just a moment...",
    "error code: 1010",
    "error code: 1020",
    "error 1010",
    "error 1020",
    "web application firewall",
)
MIN_ENCRYPTION_KEY_LEN = 24
PBKDF2_ITERATIONS = 200_000
CHUNK_SIZE = 65_536
REQUIRED_CORE_TABLES = (
    "organizations",
    "stations",
    "users",
    "shifts",
    "employees",
    "schedules",
    "schedule_versions",
)


class BackupError(RuntimeError):
    """Erro operacional controlado da rotina de backup/restore."""


@dataclass(frozen=True)
class PgConnParams:
    host: str
    port: str
    user: str
    password: str
    database: str
    sslmode: str

    def to_pg_env(self, base_env: Optional[dict[str, str]] = None) -> dict[str, str]:
        env = dict(os.environ if base_env is None else base_env)
        env["PGHOST"] = self.host
        env["PGPORT"] = self.port
        env["PGUSER"] = self.user
        env["PGPASSWORD"] = self.password
        env["PGDATABASE"] = self.database
        env["PGSSLMODE"] = self.sslmode
        return env


@dataclass(frozen=True)
class R2Config:
    endpoint: str
    bucket: str
    access_key_id: str
    secret_access_key: str
    region: str = "auto"
    prefix: str = "backups/postgres"

    @classmethod
    def from_env(cls, env: Optional[dict[str, str]] = None) -> "R2Config":
        src = os.environ if env is None else env
        endpoint = (src.get("R2_ENDPOINT") or "").strip().rstrip("/")
        account_id = (src.get("R2_ACCOUNT_ID") or "").strip()
        if not endpoint:
            if not account_id:
                raise BackupError(
                    "Defina R2_ACCOUNT_ID (ou R2_ENDPOINT para outro provedor S3-compatível)."
                )
            endpoint = f"https://{account_id}.r2.cloudflarestorage.com"
        bucket = (src.get("R2_BUCKET") or "").strip().strip("/")
        access_key = (src.get("R2_ACCESS_KEY_ID") or "").strip()
        secret_key = (src.get("R2_SECRET_ACCESS_KEY") or "").strip()
        region = (src.get("R2_REGION") or "auto").strip() or "auto"
        prefix = (src.get("R2_PREFIX") or "backups/postgres").strip().strip("/")

        missing = []
        if not bucket:
            missing.append("R2_BUCKET")
        if not access_key:
            missing.append("R2_ACCESS_KEY_ID")
        if not secret_key:
            missing.append("R2_SECRET_ACCESS_KEY")
        if missing:
            raise BackupError(f"Variáveis R2 ausentes: {', '.join(missing)}.")

        parsed = urllib.parse.urlparse(endpoint)
        if parsed.scheme not in ("https", "http") or not parsed.netloc:
            raise BackupError("R2_ENDPOINT inválido (esperado https://...).")

        return cls(
            endpoint=endpoint,
            bucket=bucket,
            access_key_id=access_key,
            secret_access_key=secret_key,
            region=region,
            prefix=prefix,
        )


def parse_postgres_url(raw_url: str, *, allow_internal: bool = False) -> PgConnParams:
    url = (raw_url or "").strip()
    if not url:
        raise BackupError("URL do PostgreSQL não informada.")
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "postgresql":
        raise BackupError("URL de banco inválida: esperado esquema postgresql:// ou postgres://.")
    host = (parsed.hostname or "").strip()
    if not host:
        raise BackupError("URL do PostgreSQL sem host.")
    if not allow_internal and host.lower().endswith(".railway.internal"):
        raise BackupError(
            "A URL informada usa host interno do Railway (*.railway.internal), "
            "inacessível fora do Railway. Use a URL pública (DATABASE_PUBLIC_URL / TCP Proxy)."
        )
    database = urllib.parse.unquote((parsed.path or "").lstrip("/"))
    if not database:
        raise BackupError("URL do PostgreSQL sem nome do banco.")
    user = urllib.parse.unquote(parsed.username or "")
    if not user:
        raise BackupError("URL do PostgreSQL sem usuário.")
    password = urllib.parse.unquote(parsed.password or "")
    port = str(parsed.port or 5432)
    query = urllib.parse.parse_qs(parsed.query)
    sslmode = (query.get("sslmode", ["prefer"])[0] or "prefer").strip()
    return PgConnParams(
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
        sslmode=sslmode,
    )


def validate_encryption_key(key: str) -> str:
    if not key or len(key) < MIN_ENCRYPTION_KEY_LEN:
        raise BackupError(
            f"BACKUP_ENCRYPTION_KEY deve ter ao menos {MIN_ENCRYPTION_KEY_LEN} caracteres."
        )
    return key


def derive_mac_key(encryption_key: str) -> bytes:
    return hashlib.sha256(b"escala-backup-mac-v1:" + encryption_key.encode("utf-8")).digest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK_SIZE), b""):
            h.update(chunk)
    return h.hexdigest()


def hmac_sha256_file(path: Path, encryption_key: str) -> str:
    mac = hmac.new(derive_mac_key(encryption_key), digestmod=hashlib.sha256)
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK_SIZE), b""):
            mac.update(chunk)
    return mac.hexdigest()


def encrypt_file(src: Path, dst: Path, encryption_key: str) -> None:
    validate_encryption_key(encryption_key)
    env = dict(os.environ)
    env["BACKUP_ENCRYPTION_KEY"] = encryption_key
    proc = subprocess.run(
        [
            "openssl",
            "enc",
            "-aes-256-cbc",
            "-salt",
            "-pbkdf2",
            "-iter",
            str(PBKDF2_ITERATIONS),
            "-in",
            str(src),
            "-out",
            str(dst),
            "-pass",
            "env:BACKUP_ENCRYPTION_KEY",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
        raise BackupError(f"Falha ao criptografar backup com openssl (código {proc.returncode}).")


def decrypt_file(src: Path, dst: Path, encryption_key: str) -> None:
    validate_encryption_key(encryption_key)
    env = dict(os.environ)
    env["BACKUP_ENCRYPTION_KEY"] = encryption_key
    proc = subprocess.run(
        [
            "openssl",
            "enc",
            "-d",
            "-aes-256-cbc",
            "-pbkdf2",
            "-iter",
            str(PBKDF2_ITERATIONS),
            "-in",
            str(src),
            "-out",
            str(dst),
            "-pass",
            "env:BACKUP_ENCRYPTION_KEY",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not dst.exists():
        raise BackupError(
            f"Falha ao descriptografar backup com openssl (código {proc.returncode}). "
            "Verifique BACKUP_ENCRYPTION_KEY."
        )


def _sigv4_sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _sigv4_signing_key(secret_key: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    k_date = _sigv4_sign(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _sigv4_sign(k_date, region)
    k_service = _sigv4_sign(k_region, service)
    return _sigv4_sign(k_service, "aws4_request")


def _encode_s3_path(path: str) -> str:
    return "/".join(urllib.parse.quote(seg, safe="-_.~") for seg in path.split("/"))


def build_sigv4_headers(
    *,
    method: str,
    endpoint: str,
    path: str,
    query_params: Optional[dict[str, str]],
    payload_sha256: str,
    access_key_id: str,
    secret_access_key: str,
    region: str = "auto",
    now: Optional[datetime] = None,
    content_type: Optional[str] = None,
) -> tuple[str, dict[str, str]]:
    dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    amz_date = dt.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = dt.strftime("%Y%m%d")

    parsed = urllib.parse.urlparse(endpoint)
    host = parsed.netloc
    encoded_path = _encode_s3_path(path if path.startswith("/") else "/" + path)

    sorted_query = sorted(
        (urllib.parse.quote(k, safe="-_.~"), urllib.parse.quote(v, safe="-_.~"))
        for k, v in (query_params or {}).items()
    )
    canonical_querystring = "&".join(f"{k}={v}" for k, v in sorted_query)

    headers_to_sign = {
        "host": host,
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
    }
    sorted_header_names = sorted(headers_to_sign.keys())
    canonical_headers = "".join(f"{k}:{headers_to_sign[k]}\n" for k in sorted_header_names)
    signed_headers = ";".join(sorted_header_names)

    canonical_request = "\n".join(
        [
            method.upper(),
            encoded_path,
            canonical_querystring,
            canonical_headers,
            signed_headers,
            payload_sha256,
        ]
    )
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    signing_key = _sigv4_signing_key(secret_access_key, date_stamp, region, "s3")
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    authorization = (
        f"AWS4-HMAC-SHA256 Credential={access_key_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    url = f"{parsed.scheme}://{host}{encoded_path}"
    if canonical_querystring:
        url = f"{url}?{canonical_querystring}"

    req_headers = {
        "Host": host,
        "User-Agent": BACKUP_USER_AGENT,
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_sha256,
        "Authorization": authorization,
    }
    if content_type:
        req_headers["Content-Type"] = content_type
    return url, req_headers


def extract_s3_error_detail(body: bytes, headers: Optional[object] = None) -> Optional[str]:
    """Extrai com segurança apenas `<Code>` do XML S3/R2 ou indica bloqueio Cloudflare/WAF."""
    raw = (body or b"")[:MAX_ERROR_BODY_BYTES]
    stripped = raw.removeprefix(b"\xef\xbb\xbf").strip()
    if stripped.startswith(b"<"):
        try:
            root = ET.fromstring(stripped)
        except ET.ParseError:
            root = None
        if root is not None and root.tag.split("}")[-1] == "Error":
            for child in root:
                if child.tag.split("}")[-1] == "Code":
                    code = (child.text or "").strip()
                    if S3_ERROR_CODE_RE.fullmatch(code):
                        return f"Code={code}"
            return None

    lower_headers: dict[str, str] = {}
    if headers is not None and hasattr(headers, "items"):
        for k, v in headers.items():
            lower_headers[str(k).lower()] = str(v).lower()

    if lower_headers.get("cf-mitigated"):
        return "Cloudflare/WAF"

    server = lower_headers.get("server", "")
    content_type = lower_headers.get("content-type", "")
    if "cloudflare" in server and "html" in content_type:
        return "Cloudflare/WAF"

    if stripped:
        text_lower = stripped.decode("utf-8", errors="ignore").lower()
        if any(marker in text_lower for marker in CLOUDFLARE_WAF_MARKERS):
            return "Cloudflare/WAF"

    return None


class R2Client:
    """Cliente S3/Cloudflare R2 minimalista com AWS Signature v4 usando apenas stdlib."""

    EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()

    def __init__(self, config: R2Config, timeout: int = 120):
        self.config = config
        self.timeout = timeout

    def _request(
        self,
        method: str,
        key: str = "",
        *,
        query_params: Optional[dict[str, str]] = None,
        body: Optional[bytes] = None,
        content_type: Optional[str] = None,
    ) -> bytes:
        path = f"/{self.config.bucket}"
        if key:
            path = f"{path}/{key.lstrip('/')}"
        payload = body if body is not None else b""
        payload_hash = self.EMPTY_SHA256 if not payload else hashlib.sha256(payload).hexdigest()
        url, headers = build_sigv4_headers(
            method=method,
            endpoint=self.config.endpoint,
            path=path,
            query_params=query_params,
            payload_sha256=payload_hash,
            access_key_id=self.config.access_key_id,
            secret_access_key=self.config.secret_access_key,
            region=self.config.region,
            content_type=content_type,
        )
        req = urllib.request.Request(
            url=url,
            data=payload if method.upper() in ("PUT", "POST") else None,
            headers=headers,
            method=method.upper(),
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            err_headers = exc.headers
            err_body = b""
            try:
                err_body = exc.read(MAX_ERROR_BODY_BYTES) or b""
            except (OSError, ValueError, AttributeError):
                err_body = b""
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            detail = extract_s3_error_detail(err_body, err_headers)
            detail_part = f" ({detail})" if detail else ""
            raise BackupError(
                f"Erro HTTP {exc.code}{detail_part} ao executar {method} no storage R2/S3."
            ) from None
        except urllib.error.URLError:
            raise BackupError(f"Erro de rede ao executar {method} no storage R2/S3.") from None

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self._request("PUT", key, body=data, content_type=content_type)

    def put_file(self, key: str, path: Path, content_type: str = "application/octet-stream") -> None:
        self.put_bytes(key, path.read_bytes(), content_type=content_type)

    def get_bytes(self, key: str) -> bytes:
        return self._request("GET", key)

    def get_file(self, key: str, dst: Path) -> None:
        dst.write_bytes(self.get_bytes(key))

    def delete_object(self, key: str) -> None:
        self._request("DELETE", key)

    def list_objects(self, prefix: Optional[str] = None) -> list[dict[str, object]]:
        eff_prefix = self.config.prefix if prefix is None else prefix
        if eff_prefix and not eff_prefix.endswith("/"):
            eff_prefix += "/"
        items: list[dict[str, object]] = []
        continuation_token: Optional[str] = None
        while True:
            params: dict[str, str] = {"list-type": "2"}
            if eff_prefix:
                params["prefix"] = eff_prefix
            if continuation_token:
                params["continuation-token"] = continuation_token
            xml_bytes = self._request("GET", "", query_params=params)
            root = ET.fromstring(xml_bytes)
            is_truncated = False
            next_token = None
            for child in root:
                tag = child.tag.split("}")[-1]
                if tag == "Contents":
                    obj: dict[str, object] = {}
                    for sub in child:
                        sub_tag = sub.tag.split("}")[-1]
                        if sub_tag == "Key":
                            obj["key"] = sub.text or ""
                        elif sub_tag == "Size":
                            obj["size"] = int(sub.text or "0")
                        elif sub_tag == "LastModified":
                            obj["last_modified"] = sub.text or ""
                    if obj.get("key"):
                        items.append(obj)
                elif tag == "IsTruncated":
                    is_truncated = (child.text or "").strip().lower() == "true"
                elif tag == "NextContinuationToken":
                    next_token = (child.text or "").strip() or None
            if not is_truncated or not next_token:
                break
            continuation_token = next_token
        return items


def parse_backup_timestamp(key: str) -> Optional[datetime]:
    match = BACKUP_FILE_RE.search(key)
    if not match:
        return None
    return datetime.strptime(match.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)


def meta_key_for_backup(backup_key: str) -> str:
    if not backup_key.endswith(".dump.enc"):
        raise BackupError(f"Chave de backup inválida (esperado .dump.enc): {backup_key}")
    return backup_key[: -len(".dump.enc")] + ".meta.json"


def select_keys_to_prune(
    objects: list[dict[str, object]],
    *,
    retention_days: int,
    min_keep: int,
    now: Optional[datetime] = None,
) -> list[str]:
    """Seleciona chaves (.dump.enc + .meta.json) fora da janela de retenção, preservando >= min_keep."""
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = ref_now - timedelta(days=max(1, retention_days))
    all_keys = {str(o["key"]) for o in objects if o.get("key")}

    dated_backups: list[tuple[datetime, str]] = []
    for key in all_keys:
        ts = parse_backup_timestamp(key)
        if ts is not None:
            dated_backups.append((ts, key))

    dated_backups.sort(key=lambda item: item[0], reverse=True)
    to_delete: list[str] = []
    for idx, (ts, key) in enumerate(dated_backups):
        if idx < max(1, min_keep):
            continue
        if ts < cutoff:
            to_delete.append(key)
            meta_key = meta_key_for_backup(key)
            if meta_key in all_keys:
                to_delete.append(meta_key)
    return to_delete


def _require_tool(name: str) -> str:
    resolved = shutil.which(name)
    if not resolved:
        raise BackupError(f"Ferramenta obrigatória não encontrada no PATH: {name}")
    return resolved


def _detect_pg_dump_version() -> tuple[str, Optional[int]]:
    proc = subprocess.run(["pg_dump", "--version"], capture_output=True, text=True, check=False)
    ver_str = (proc.stdout or proc.stderr or "").strip()
    m = re.search(r"(\d+)(?:\.\d+)?", ver_str)
    major = int(m.group(1)) if m else None
    return ver_str, major


def run_pg_dump(pg: PgConnParams, dst: Path) -> None:
    _require_tool("pg_dump")
    _require_tool("pg_restore")
    proc = subprocess.run(
        [
            "pg_dump",
            "--format=custom",
            "--compress=6",
            "--no-owner",
            "--no-privileges",
            "--file",
            str(dst),
        ],
        env=pg.to_pg_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
        err_hint = (proc.stderr or "").splitlines()[:2]
        safe_hint = " | ".join(line for line in err_hint if "password" not in line.lower())
        raise BackupError(f"pg_dump falhou (código {proc.returncode}). {safe_hint}".strip())

    # Valida integridade estrutural do arquivo custom do PostgreSQL antes de subir
    check = subprocess.run(
        ["pg_restore", "--list", str(dst)],
        capture_output=True,
        text=True,
        check=False,
    )
    if check.returncode != 0 or "TABLE" not in (check.stdout or ""):
        raise BackupError("Arquivo gerado pelo pg_dump falhou na validação pg_restore --list.")


def cmd_backup(args: argparse.Namespace) -> int:
    started = time.monotonic()
    _require_tool("openssl")

    pg = parse_postgres_url(
        os.environ.get("BACKUP_DATABASE_URL") or os.environ.get("DATABASE_URL") or "",
        allow_internal=args.allow_internal,
    )
    enc_key = validate_encryption_key(os.environ.get("BACKUP_ENCRYPTION_KEY") or "")
    r2_cfg = R2Config.from_env()
    client = R2Client(r2_cfg)

    retention_days = int(os.environ.get("BACKUP_RETENTION_DAYS", str(args.retention_days)))
    min_keep = int(os.environ.get("BACKUP_MIN_KEEP", str(args.min_keep)))

    now_utc = datetime.now(timezone.utc)
    stamp = now_utc.strftime("%Y%m%d-%H%M%S")
    base_name = f"escala-pg-{stamp}Z"
    dump_key = f"{r2_cfg.prefix}/{base_name}.dump.enc" if r2_cfg.prefix else f"{base_name}.dump.enc"
    meta_key = f"{r2_cfg.prefix}/{base_name}.meta.json" if r2_cfg.prefix else f"{base_name}.meta.json"

    pg_dump_ver, pg_major = _detect_pg_dump_version()

    with tempfile.TemporaryDirectory(prefix="escala-bkp-") as tmp_dir:
        tmp = Path(tmp_dir)
        dump_path = tmp / f"{base_name}.dump"
        enc_path = tmp / f"{base_name}.dump.enc"

        run_pg_dump(pg, dump_path)
        plaintext_bytes = dump_path.stat().st_size
        plaintext_sha256 = sha256_file(dump_path)

        encrypt_file(dump_path, enc_path, enc_key)
        ciphertext_bytes = enc_path.stat().st_size
        ciphertext_sha256 = sha256_file(enc_path)
        ciphertext_hmac = hmac_sha256_file(enc_path, enc_key)

        metadata = {
            "schema": "escala-backup-meta-v1",
            "created_at_utc": now_utc.isoformat(),
            "filename": f"{base_name}.dump.enc",
            "format": "pg_dump-custom",
            "pg_dump_version": pg_dump_ver,
            "pg_major": pg_major,
            "cipher": f"openssl-aes-256-cbc-pbkdf2-{PBKDF2_ITERATIONS}",
            "plaintext_bytes": plaintext_bytes,
            "plaintext_sha256": plaintext_sha256,
            "ciphertext_bytes": ciphertext_bytes,
            "ciphertext_sha256": ciphertext_sha256,
            "ciphertext_hmac_sha256": ciphertext_hmac,
        }

        client.put_file(dump_key, enc_path, content_type="application/octet-stream")
        client.put_bytes(
            meta_key,
            json.dumps(metadata, indent=2, sort_keys=True).encode("utf-8"),
            content_type="application/json",
        )

    objects = client.list_objects()
    prune_keys = select_keys_to_prune(
        objects,
        retention_days=retention_days,
        min_keep=min_keep,
        now=now_utc,
    )
    for key in prune_keys:
        client.delete_object(key)

    elapsed = time.monotonic() - started
    print(
        f"[OK] Backup concluído: {base_name}.dump.enc | "
        f"plano={plaintext_bytes}B cifrado={ciphertext_bytes}B | "
        f"sha256={plaintext_sha256[:12]} | removidos_retencao={len(prune_keys)} | "
        f"duracao={elapsed:.2f}s"
    )
    return 0


def _list_dated_backups(client: R2Client) -> list[tuple[datetime, dict[str, object]]]:
    dated: list[tuple[datetime, dict[str, object]]] = []
    for obj in client.list_objects():
        key = str(obj.get("key") or "")
        ts = parse_backup_timestamp(key)
        if ts is not None:
            dated.append((ts, obj))
    dated.sort(key=lambda item: item[0], reverse=True)
    return dated


def cmd_list(args: argparse.Namespace) -> int:
    client = R2Client(R2Config.from_env())
    dated = _list_dated_backups(client)
    if not dated:
        print("Nenhum backup encontrado.")
        return 0
    for ts, obj in dated[: args.limit]:
        name = str(obj["key"]).rsplit("/", 1)[-1]
        print(f"{ts.strftime('%Y-%m-%d %H:%M:%SZ')}  {int(obj.get('size', 0)):>10}B  {name}")
    return 0


def download_and_decrypt_backup(
    client: R2Client,
    encryption_key: str,
    dst_dump: Path,
    *,
    backup_key: Optional[str] = None,
) -> dict[str, object]:
    validate_encryption_key(encryption_key)
    _require_tool("openssl")

    if not backup_key:
        dated = _list_dated_backups(client)
        if not dated:
            raise BackupError("Nenhum backup disponível no bucket.")
        backup_key = str(dated[0][1]["key"])

    meta_key = meta_key_for_backup(backup_key)
    meta = json.loads(client.get_bytes(meta_key).decode("utf-8"))

    with tempfile.TemporaryDirectory(prefix="escala-dec-") as tmp_dir:
        enc_path = Path(tmp_dir) / "backup.dump.enc"
        client.get_file(backup_key, enc_path)

        expected_ct_sha = str(meta.get("ciphertext_sha256") or "")
        actual_ct_sha = sha256_file(enc_path)
        if not expected_ct_sha or not hmac.compare_digest(expected_ct_sha, actual_ct_sha):
            raise BackupError("Integridade do arquivo criptografado falhou (SHA-256 divergente).")

        expected_hmac = str(meta.get("ciphertext_hmac_sha256") or "")
        actual_hmac = hmac_sha256_file(enc_path, encryption_key)
        if not expected_hmac or not hmac.compare_digest(expected_hmac, actual_hmac):
            raise BackupError(
                "Autenticação HMAC do backup falhou (arquivo adulterado ou BACKUP_ENCRYPTION_KEY incorreta)."
            )

        decrypt_file(enc_path, dst_dump, encryption_key)

        expected_pt_sha = str(meta.get("plaintext_sha256") or "")
        actual_pt_sha = sha256_file(dst_dump)
        if not expected_pt_sha or not hmac.compare_digest(expected_pt_sha, actual_pt_sha):
            dst_dump.unlink(missing_ok=True)
            raise BackupError("Integridade do dump descriptografado falhou (SHA-256 divergente).")

    return meta


def cmd_download(args: argparse.Namespace) -> int:
    enc_key = validate_encryption_key(os.environ.get("BACKUP_ENCRYPTION_KEY") or "")
    client = R2Client(R2Config.from_env())
    dst = Path(args.output)
    meta = download_and_decrypt_backup(client, enc_key, dst, backup_key=args.key or None)
    print(
        f"[OK] Backup baixado e verificado: {meta.get('filename')} -> {dst} "
        f"(sha256={str(meta.get('plaintext_sha256', ''))[:12]})"
    )
    return 0


def cmd_meta(args: argparse.Namespace) -> int:
    """Imprime metadados técnicos não sensíveis do backup (ex.: pg_major para ensaio de restore)."""
    client = R2Client(R2Config.from_env())
    backup_key = args.key or None
    if not backup_key:
        dated = _list_dated_backups(client)
        if not dated:
            raise BackupError("Nenhum backup disponível no bucket.")
        backup_key = str(dated[0][1]["key"])
    meta = json.loads(client.get_bytes(meta_key_for_backup(backup_key)).decode("utf-8"))
    safe_meta = {
        "created_at_utc": meta.get("created_at_utc"),
        "filename": meta.get("filename"),
        "pg_major": meta.get("pg_major"),
        "plaintext_bytes": meta.get("plaintext_bytes"),
        "ciphertext_bytes": meta.get("ciphertext_bytes"),
    }
    print(json.dumps(safe_meta))
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    if not args.confirm_restore:
        raise BackupError(
            "Restauração sobrescreve tabelas no banco alvo. "
            "Informe --confirm-restore para executar."
        )
    started = time.monotonic()
    _require_tool("pg_restore")

    target_url = os.environ.get("TARGET_DATABASE_URL") or ""
    pg = parse_postgres_url(target_url, allow_internal=True)
    enc_key = validate_encryption_key(os.environ.get("BACKUP_ENCRYPTION_KEY") or "")
    client = R2Client(R2Config.from_env())

    with tempfile.TemporaryDirectory(prefix="escala-rst-") as tmp_dir:
        dump_path = Path(tmp_dir) / "restore.dump"
        meta = download_and_decrypt_backup(client, enc_key, dump_path, backup_key=args.key or None)

        proc = subprocess.run(
            [
                "pg_restore",
                "--clean",
                "--if-exists",
                "--no-owner",
                "--no-privileges",
                "--exit-on-error",
                "--dbname",
                pg.database,
                str(dump_path),
            ],
            env=pg.to_pg_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            err_lines = (proc.stderr or "").splitlines()[:3]
            safe_err = " | ".join(line for line in err_lines if "password" not in line.lower())
            raise BackupError(f"pg_restore falhou (código {proc.returncode}). {safe_err}".strip())

    elapsed = time.monotonic() - started
    print(
        f"[OK] Restauração concluída: {meta.get('filename')} | "
        f"sha256={str(meta.get('plaintext_sha256', ''))[:12]} | duracao={elapsed:.2f}s"
    )
    return 0


def cmd_verify_db(_args: argparse.Namespace) -> int:
    """Valida banco restaurado (somente contagens e integridade SHA-256 — sem dados pessoais)."""
    try:
        import psycopg2
        import psycopg2.extras
    except ImportError as exc:
        raise BackupError("psycopg2-binary é obrigatório para verify-db.") from exc

    repo_root = str(Path(__file__).resolve().parent.parent)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from solver import compute_schedule_legal_hash

    target_url = os.environ.get("TARGET_DATABASE_URL") or ""
    pg = parse_postgres_url(target_url, allow_internal=True)

    conn = psycopg2.connect(
        host=pg.host,
        port=int(pg.port),
        user=pg.user,
        password=pg.password,
        dbname=pg.database,
        sslmode=pg.sslmode,
    )
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
            )
            existing_tables = {row["table_name"] for row in cur.fetchall()}
            missing = [t for t in REQUIRED_CORE_TABLES if t not in existing_tables]
            if missing:
                raise BackupError(f"Tabelas essenciais ausentes no banco restaurado: {', '.join(missing)}")

            counts: dict[str, int] = {}
            for tbl in REQUIRED_CORE_TABLES:
                cur.execute(f'SELECT COUNT(*) AS c FROM "{tbl}"')
                counts[tbl] = int(cur.fetchone()["c"])

            cur.execute(
                "SELECT id, station_id, legal_hash, result_json FROM schedules WHERE status = 'published'"
            )
            published_rows = cur.fetchall()
            invalid_hashes = 0
            for row in published_rows:
                stored_hash = row.get("legal_hash") or ""
                data = json.loads(row.get("result_json") or "{}")
                computed = compute_schedule_legal_hash(int(row["station_id"]), data)
                if not stored_hash or not hmac.compare_digest(stored_hash, computed):
                    invalid_hashes += 1

            summary = ", ".join(f"{k}={v}" for k, v in counts.items())
            print(f"[OK] Tabelas essenciais verificadas: {summary}")
            print(
                f"[OK] Escalas publicadas: {len(published_rows)} verificadas, "
                f"{invalid_hashes} com hash divergente."
            )
            if invalid_hashes > 0:
                raise BackupError(f"{invalid_hashes} escala(s) publicada(s) falharam na verificação SHA-256.")
    finally:
        conn.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Backup criptografado e restauração (PostgreSQL <-> Cloudflare R2).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bkp = sub.add_parser("backup", help="Executa pg_dump, criptografa, envia ao R2 e aplica retenção.")
    p_bkp.add_argument("--retention-days", type=int, default=30)
    p_bkp.add_argument("--min-keep", type=int, default=8)
    p_bkp.add_argument("--allow-internal", action="store_true")
    p_bkp.set_defaults(func=cmd_backup)

    p_list = sub.add_parser("list", help="Lista backups disponíveis no bucket R2.")
    p_list.add_argument("--limit", type=int, default=20)
    p_list.set_defaults(func=cmd_list)

    p_meta = sub.add_parser("meta", help="Exibe metadados técnicos do backup mais recente ou especificado.")
    p_meta.add_argument("--key", default="", help="Chave completa no bucket (padrão: mais recente).")
    p_meta.set_defaults(func=cmd_meta)

    p_dl = sub.add_parser("download", help="Baixa, verifica HMAC/SHA-256 e descriptografa um backup.")
    p_dl.add_argument("--key", default="", help="Chave completa no bucket (padrão: mais recente).")
    p_dl.add_argument("--output", required=True, help="Caminho de saída do arquivo .dump.")
    p_dl.set_defaults(func=cmd_download)

    p_rst = sub.add_parser("restore", help="Baixa, verifica, descriptografa e restaura em TARGET_DATABASE_URL.")
    p_rst.add_argument("--key", default="", help="Chave completa no bucket (padrão: mais recente).")
    p_rst.add_argument("--confirm-restore", action="store_true", help="Confirma sobrescrita do banco alvo.")
    p_rst.set_defaults(func=cmd_restore)

    p_ver = sub.add_parser("verify-db", help="Valida tabelas e hashes SHA-256 em TARGET_DATABASE_URL.")
    p_ver.set_defaults(func=cmd_verify_db)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BackupError as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
