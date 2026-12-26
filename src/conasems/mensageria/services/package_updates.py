"""Consulta isolada de versões; o serviço web somente lê o resultado publicado."""
import json
import os
import re
import stat
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

STATE = Path("/var/lib/conasems-mensageria-updates/snapshot.json")
APT_STAMP = Path("/var/lib/apt/periodic/update-success-stamp")
APT_MANUAL_STAMP = Path("/var/lib/apt/periodic/conasems-mensageria-update-success-stamp")
SCOPE = Path(__file__).resolve().parents[4] / "deploy/updates-debian.txt"
AUDITOR = Path("/opt/conasems-mensageria-audit-venv/bin/python")
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
STALE_SECONDS = 36 * 3600
APT_STALE_SECONDS = 48 * 3600
SOURCES = {
    "debian": "Sistema operacional — Debian",
    "application": "Python — Mensageria",
    "backup": "Python — Backup Google Cloud",
}
PYTHONS = {
    "application": Path("/opt/conasems.mensageria/venv/bin/python"),
    "backup": Path("/opt/conasems-backup-gcs-venv/bin/python"),
}
ERRORS = {
    "timeout": "Tempo limite da consulta excedido.",
    "command": "Não foi possível consultar as versões disponíveis.",
    "format": "Resultado da consulta incompleto ou em formato inesperado.",
    "missing": "Ambiente Python não encontrado.",
    "audit_missing": "pip-audit não instalado no ambiente de auditoria.",
}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+:-]{0,199}\Z")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+~:!-]{0,199}\Z")
APT_LINE = re.compile(r"([^/\s]+)/(\S+)\s+(\S+)\s+(\S+)\s+\[upgradable from: (\S+)\]")


class QueryError(Exception):
    pass


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")


def row(name, installed, available, arch="", security=False):
    if (not isinstance(name, str) or not NAME.fullmatch(name)
            or not isinstance(installed, str) or not VERSION.fullmatch(installed)
            or not isinstance(available, str) or not VERSION.fullmatch(available)
            or installed == available or type(security) is not bool
            or not isinstance(arch, str) or (arch and not NAME.fullmatch(arch))):
        raise QueryError("format")
    return {"name": name, "installed": installed, "available": available, "arch": arch, "security": security}


def validated_rows(rows):
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise QueryError("format")
    result = []
    seen = set()
    for item in rows:
        if not isinstance(item, dict):
            raise QueryError("format")
        r = row(item.get("name"), item.get("installed"),
                item.get("available"), item.get("arch"), item.get("security", False))
        key = (r["name"].lower(), r["arch"])
        if key in seen:
            raise QueryError("format")
        seen.add(key)
        result.append(r)
    return sorted(result, key=lambda r: (r["name"].lower(), r["arch"]))


def parse_apt(output):
    rows = []
    if not output.strip():
        raise QueryError("format")
    for line in output.splitlines():
        line = line.strip()
        if not line or line == "Listing...":
            continue
        match = APT_LINE.fullmatch(line)
        if not match:
            raise QueryError("format")
        name, suites, version, arch, installed = match.groups()
        security = any(suite in ("trixie-security", "stable-security") for suite in suites.split(","))
        rows.append(row(name, installed, version, arch, security))
    if not rows and "Listing..." not in output.splitlines():
        raise QueryError("format")
    return validated_rows(rows)


def parse_pip(output):
    try:
        data = json.loads(output)
    except (ValueError, RecursionError) as exc:
        raise QueryError("format") from exc
    if not isinstance(data, list) or len(data) > MAX_ROWS:
        raise QueryError("format")
    rows = []
    for item in data:
        if not isinstance(item, dict):
            raise QueryError("format")
        rows.append(row(item.get("name"), item.get("version"), item.get("latest_version")))
    return validated_rows(rows)


def command_env():
    # Nunca herda o .env da aplicação, credenciais, PYTHONPATH ou config do pip.
    return {
        "PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C",
        "HOME": "/nonexistent", "PIP_CONFIG_FILE": "/dev/null",
        "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
    }


def run_query(argv, timeout, *, apt=False, audit=False):
    try:
        # Arquivos temporários evitam buffers ilimitados em memória.
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            result = subprocess.run(
                [str(v) for v in argv], env=command_env(), cwd="/",
                stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                timeout=timeout, check=False,
            )
            out.seek(0)
            err.seek(0)
            content, diagnostics = out.read(MAX_BYTES + 1), err.read(65537)
        if len(content) > MAX_BYTES or len(diagnostics) > 65536:
            raise QueryError("format")
        if result.returncode not in ((0, 1) if audit else (0,)):
            raise QueryError("command")
        # Mesmo com exit code 0, diagnóstico de falha pode indicar resultado
        # parcial (por exemplo, consultas PyPI individuais malsucedidas).
        messages = diagnostics.decode("utf-8", errors="strict").strip()
        if apt:
            messages = messages.replace(
                "WARNING: apt does not have a stable CLI interface. Use with caution in scripts.", ""
            ).strip()
        if messages and not audit:
            raise QueryError("command")
        decoded = content.decode("utf-8", errors="strict")
        return (decoded, result.returncode) if audit else decoded
    except subprocess.TimeoutExpired as exc:
        raise QueryError("timeout") from exc
    except (OSError, UnicodeError) as exc:
        raise QueryError("command") from exc


def load_scope(path=SCOPE):
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise QueryError("command") from exc
    rules = tuple(line.split("#", 1)[0].strip() for line in raw.splitlines())
    rules = tuple(x for x in rules if x)
    if not rules or len(rules) > 300 or any(not re.fullmatch(r"[a-z0-9][a-z0-9.+-]{0,100}\*?", x) for x in rules):
        raise QueryError("format")
    return rules


def selected(name, rules):
    return any(name.startswith(rule[:-1]) if rule.endswith("*") else name == rule for rule in rules)


def apt_query():
    # Apenas listas locais: não executa update, upgrade nem instala pacotes.
    rules = load_scope()
    rows = parse_apt(run_query(
        ["/usr/bin/apt", "-o", "APT::Color=0", "-o", "Dir::Cache::pkgcache=",
         "-o", "Dir::Cache::srcpkgcache=", "list", "--upgradable"], 60, apt=True
    ))
    return [item for item in rows if selected(item["name"], rules)]


def pip_query(python):
    try:
        python.stat()
    except FileNotFoundError:
        raise QueryError("missing") from None
    except OSError as exc:
        raise QueryError("command") from exc
    # Apenas consulta metadados de versões no PyPI oficial. Exclui o projeto
    # local (inclusive nome normalizado) e demais instalações editáveis.
    return parse_pip(run_query([
        python, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
        "--no-input", "--no-cache-dir", "--no-color", "--keyring-provider", "disabled",
        "list", "--outdated", "--format=json", "--exclude-editable",
        "--exclude", "conasems-mensageria", "--index-url", "https://pypi.org/simple",
        "--timeout", "10", "--retries", "1",
    ], 240))


def parse_audit(output, code):
    try:
        data = json.loads(output)
    except (ValueError, RecursionError) as exc:
        raise QueryError("format") from exc
    deps = data.get("dependencies") if isinstance(data, dict) else None
    if not isinstance(deps, list) or not deps or len(deps) > MAX_ROWS:
        raise QueryError("format")
    findings, skipped = {}, []
    checked = set()
    for dep in deps:
        if not isinstance(dep, dict):
            raise QueryError("format")
        name = dep.get("name")
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise QueryError("format")
        if "skip_reason" in dep:
            skipped.append(name)
            continue
        version, vulns = dep.get("version"), dep.get("vulns")
        if not isinstance(version, str) or not VERSION.fullmatch(version) or not isinstance(vulns, list):
            raise QueryError("format")
        normalized = re.sub(r"[-_.]+", "-", name).lower()
        checked.add((normalized, version))
        for v in vulns:
            if not isinstance(v, dict) or not isinstance(v.get("id"), str) or not NAME.fullmatch(v["id"]):
                raise QueryError("format")
            fixes = v.get("fix_versions", [])
            if not isinstance(fixes, list) or any(not isinstance(f, str) or not VERSION.fullmatch(f) for f in fixes):
                raise QueryError("format")
            key = (normalized, version, v["id"])
            finding = findings.setdefault(key, {"name": normalized, "installed": version, "id": v["id"], "fixes": []})
            finding["fixes"] = sorted(set(finding["fixes"]) | set(fixes))
            if len(findings) > MAX_ROWS:
                raise QueryError("format")
    if bool(findings) != (code == 1):
        raise QueryError("command")
    return {"state":"ok", "checked":len(checked), "findings":list(findings.values()), "skipped":sorted(set(skipped)), "error":None}


def audit_query(python):
    try:
        if not AUDITOR.is_file():
            raise QueryError("audit_missing")
    except OSError as exc:
        raise QueryError("command") from exc
    paths = sorted(python.parent.parent.glob("lib/python*/site-packages"))
    if not paths:
        raise QueryError("missing")
    with tempfile.TemporaryDirectory(prefix="mensageria-audit-") as cache:
        argv = [AUDITOR, "-I", "-m", "pip_audit", "--format=json", "--desc=off", "--aliases=off",
                "--progress-spinner=off", "--vulnerability-service=pypi", "--timeout=10", "--cache-dir", cache]
        for path in paths:
            argv.extend(["--path", path])
        output, code = run_query(argv, 240, audit=True)
    return parse_audit(output, code)


def apt_stamp():
    # Marcadores reais de sucesso: rotina periódica do APT ou atualização
    # manual estrita registrada pelo administrador. Não inferir sucesso
    # pela data de arquivos de listas, que podem estar parcialmente antigos.
    stamps = []
    for path in (APT_STAMP, APT_MANUAL_STAMP):
        try:
            info = path.lstat()
            if (stat.S_ISREG(info.st_mode) and info.st_uid == 0
                    and not info.st_mode & 0o022 and info.st_mtime > 0):
                stamps.append(int(info.st_mtime))
        except OSError:
            pass
    return max(stamps, default=None)


def collect(now=None):
    results = {}
    queries = {"debian": apt_query,
               **{key: (lambda path=path: pip_query(path)) for key, path in PYTHONS.items()}}
    for key, query in queries.items():
        try:
            results[key] = {"state": "ok", "rows": query(), "error": None}
        except QueryError as exc:
            code = str(exc)
            if code not in ERRORS:
                code = "command"
            results[key] = {"state": "missing" if key == "backup" and code == "missing" else "error",
                            "rows": [], "error": code}
    audits = {}
    for key, python in PYTHONS.items():
        try:
            audits[key] = audit_query(python)
        except (QueryError, OSError) as exc:
            audits[key] = {"state":"error", "checked":0, "findings":[], "skipped":[],
                           "error":str(exc) if isinstance(exc, QueryError) and str(exc) in ERRORS else "command"}
    return {"schema": 2, "audits": audits, "checked_at": int(time.time() if now is None else now),
            "apt_stamp": apt_stamp(), "sources": results}


def publish(data, path=STATE):
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise QueryError("format")
    fd, temp = tempfile.mkstemp(prefix=".updates-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_BYTES or st.st_mode & 0o077:
            raise QueryError("format")
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise QueryError("format")
    return json.loads(raw)


def snapshot(path=STATE, now=None):
    """Valida o snapshot e diferencia erro, atraso e zero atualizações."""
    now = time.time() if now is None else now
    try:
        data = read(path)
        if (not isinstance(data, dict) or data.get("schema") != 2
                or type(data.get("checked_at")) is not int
                or not 0 < data["checked_at"] <= now + 300
                or not isinstance(data.get("sources"), dict)
                or set(data["sources"]) != set(SOURCES)):
            raise QueryError("format")
        checked = data["checked_at"]
        stamp = data.get("apt_stamp")
        if stamp is not None and (type(stamp) is not int or not 0 < stamp <= checked + 300):
            raise QueryError("format")
        source_list = []
        for key, label in SOURCES.items():
            source = data["sources"][key]
            if not isinstance(source, dict):
                raise QueryError("format")
            state, error = source.get("state"), source.get("error")
            rows = validated_rows(source.get("rows"))
            if state == "ok":
                if error is not None:
                    raise QueryError("format")
            elif state == "error" or (state == "missing" and key == "backup"):
                if rows or not isinstance(error, str) or error not in ERRORS:
                    raise QueryError("format")
            else:
                raise QueryError("format")
            stale = state == "ok" and now - checked > STALE_SECONDS
            apt_uncertain = key == "debian" and (stamp is None or now - stamp > APT_STALE_SECONDS)
            source_list.append({
                "key": key, "label": label, "state": state, "rows": rows, "count": len(rows),
                "error": ERRORS.get(error), "stale": stale, "apt_uncertain": apt_uncertain,
            })
        audits = data.get("audits")
        if not isinstance(audits, dict) or set(audits) != set(PYTHONS):
            raise QueryError("format")
        for key, a in audits.items():
            if not isinstance(a, dict) or not isinstance(a.get("findings"), list) or not isinstance(a.get("skipped"), list):
                raise QueryError("format")
            if type(a.get("checked")) is not int or not 0 <= a["checked"] <= MAX_ROWS:
                raise QueryError("format")
            if len(a["findings"]) > MAX_ROWS or len(a["skipped"]) > MAX_ROWS:
                raise QueryError("format")
            if a.get("state") == "ok":
                if a.get("error") is not None:
                    raise QueryError("format")
                # Reutiliza o validador do formato externo para a publicação.
                deps = [{"name": f["name"], "version": f["installed"],
                         "vulns": [{"id": f["id"], "fix_versions": f["fixes"]}]} for f in a["findings"]]
                if deps:
                    a["findings"] = parse_audit(json.dumps({"dependencies": deps}), 1)["findings"]
                if any(not isinstance(n, str) or not NAME.fullmatch(n) for n in a["skipped"]):
                    raise QueryError("format")
            elif a.get("state") != "error" or a["findings"] or a["skipped"] or a.get("error") not in ERRORS:
                raise QueryError("format")
            a["error"] = ERRORS.get(a["error"])
        return {"state": "ok", "audits": audits, "stale": now - checked > STALE_SECONDS, "checked_at": iso(checked),
                "apt_stamp": iso(stamp) if stamp is not None else None, "sources": source_list}
    except FileNotFoundError:
        return {"state": "uninitialized"}
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, QueryError):
        return {"state": "unavailable"}
