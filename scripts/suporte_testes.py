"""Execução de uma suíte em processo descartável, sem dados ou Meta reais.

Não é uma sandbox de código hostil: protege contra acessos acidentais do código
Python testado. O processo é descartado depois da suíte.
"""
import importlib.util
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time
import traceback
import unittest
from urllib.parse import urlsplit, unquote

ROOT = Path(__file__).resolve().parents[1]

def _isolar(directory):
    if not __debug__:
        raise RuntimeError("Execute sem -O: os testes legados usam assert.")
    directory = directory.resolve()
    for key in list(os.environ):
        if key.startswith(("META_", "MENSAGERIA_")):
            del os.environ[key]
    os.environ.update({
        "MENSAGERIA_DB_PATH": str(directory / "test.db"),
        "MENSAGERIA_DISPATCHER_ENABLED": "false",
        "MENSAGERIA_INBOX_REPLY_ENABLED": "false",
        "MENSAGERIA_INBOX_REPLY_STAFF_ENABLED": "false",
        "MENSAGERIA_ADMIN_ENABLED": "false",
        "MENSAGERIA_ADMIN_SECRET_KEY": secrets.token_hex(48),
        "TMPDIR": str(directory),
        "TEMP": str(directory),
        "TMP": str(directory),
        "PYTHON_DOTENV_DISABLED": "1",
    })
    tempfile.tempdir = str(directory)
    # O código de produção chama load_dotenv também durante as operações.
    import dotenv
    dotenv.load_dotenv = lambda *args, **kwargs: False
    violations = []

    def deny(event):
        violations.append(event)
        raise PermissionError(f"Operação externa bloqueada no teste: {event}")

    def audit(event, args):
        if event == "sqlite3.connect":
            name = os.fsdecode(args[0])
            if name == ":memory:":
                return
            if not name:
                deny(event)
            if name.startswith("file:"):
                # Permite somente a URI canônica de leitura do snapshot SQLite
                # dentro da pasta descartável; nenhuma outra opção SQLite.
                try:
                    u = urlsplit(name)
                    path = Path(unquote(u.path)).resolve()
                    allowed = (not u.netloc and u.query == "mode=ro" and not u.fragment
                               and name == path.as_uri() + "?mode=ro"
                               and path.is_relative_to(directory))
                except (ValueError, OSError):
                    allowed = False
                if not allowed:
                    deny(event)
            elif not Path(name).resolve().is_relative_to(directory):
                deny(event)
        elif event == "socket.bind":
            # urllib3 testa se IPv6 local está disponível durante a importação.
            # Permite apenas bind de loopback; connect e sendto seguem bloqueados.
            addr = args[1]
            if not isinstance(addr, tuple) or addr[0] not in ("127.0.0.1", "::1"):
                deny(event)
        elif event in ("socket.connect", "socket.getaddrinfo",
                       "socket.gethostbyname", "socket.gethostbyaddr",
                       "socket.sendto"):
            deny(event)
        elif event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.exec"):
            deny(event)

    sys.addaudithook(audit)
    # O dashboard consulta o status systemd; simular apenas a consulta de
    # leitura prevista, sem chamar o systemd real e sem ocultar outros comandos.
    import subprocess
    original_run = subprocess.run
    def run(args, *a, **kw):
        if (isinstance(args, (list, tuple)) and list(args[:3]) ==
                ["/usr/bin/systemctl", "show", "conasems-mensageria-dispatcher.service"]):
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="")
        return original_run(args, *a, **kw)
    subprocess.run = run
    return violations

def executar_arquivo(filename, result_path=None):
    """Entrada direta e do agregador. Sempre executada em processo próprio."""
    path = Path(filename).resolve()
    if path.parent != ROOT / "scripts" or not path.name.startswith("testar_") or path.name == "testar_tudo.py":
        raise ValueError("Suíte inválida.")
    started = time.monotonic()
    summary = dict(tests=0, passed=0, failures=0, errors=0, skipped=0,
                   expected_failures=0, unexpected_successes=0, infrastructure=0, ok=False, seconds=0.0)
    try:
        with tempfile.TemporaryDirectory(prefix="conasems-suite-") as tmp:
            violations = _isolar(Path(tmp))
            sys.path.insert(0, str(ROOT / "src"))
            sys.path.insert(0, str(ROOT / "scripts"))
            # CWD temporário também protege arquivos relativos; os testes
            # de templates localizam o projeto por __file__.
            os.chdir(tmp)
            spec = importlib.util.spec_from_file_location(path.stem, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[path.stem] = module
            spec.loader.exec_module(module)
            suite = unittest.defaultTestLoader.loadTestsFromModule(module)
            if suite.countTestCases() == 0:
                raise RuntimeError("A suíte não contém testes.")
            class CountingResult(unittest.TextTestResult):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, **kwargs)
                    self.passed = 0
                def addSuccess(self, test):
                    self.passed += 1
                    super().addSuccess(test)
            result = unittest.TextTestRunner(verbosity=2, buffer=True, resultclass=CountingResult).run(suite)
            summary.update(tests=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                           skipped=len(result.skipped), expected_failures=len(result.expectedFailures),
                           unexpected_successes=len(result.unexpectedSuccesses))
            summary["passed"] = result.passed
            summary["ok"] = result.wasSuccessful() and not violations
            if violations:
                summary["infrastructure"] = 1
                print("ERRO: tentativa de operação externa bloqueada: " + ", ".join(sorted(set(violations))), file=sys.stderr)
    except Exception:
        traceback.print_exc()
        summary["infrastructure"] = 1
    finally:
        summary["seconds"] = round(time.monotonic() - started, 3)
        if result_path:
            Path(result_path).write_text(json.dumps(summary), encoding="utf-8")
    return 0 if summary["ok"] else 1

if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Uso interno: suporte_testes.py SUITE RESULTADO_JSON")
    raise SystemExit(executar_arquivo(sys.argv[1], sys.argv[2]))
