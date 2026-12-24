#!/usr/bin/env python3
"""Suíte completa, um subprocesso sem configuração de produção por arquivo."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", action="append", help="Filtro por nome; pode repetir.")
    parser.add_argument("--listar", action="store_true")
    parser.add_argument("--timeout", type=int, default=180, help="Segundos máximos por suíte.")
    args = parser.parse_args()
    if not __debug__ or args.timeout <= 0:
        parser.error("Execute sem -O e use timeout positivo.")
    suites = sorted(p for p in HERE.glob("testar_*.py") if p.name != "testar_tudo.py")
    if args.suite:
        suites = [p for p in suites if any(s in p.stem for s in args.suite)]
    if not suites:
        parser.error("Nenhuma suíte encontrada.")
    if args.listar:
        print("\n".join(p.name for p in suites))
        print(f"Total de suítes: {len(suites)}")
        return 0
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("META_", "MENSAGERIA_")) and k not in ("PYTHONOPTIMIZE",)}
    env["PYTHON_DOTENV_DISABLED"] = "1"
    totals = {k: 0 for k in ("tests", "passed", "failures", "errors", "skipped",
                             "expected_failures", "unexpected_successes", "infrastructure")}
    rows = []
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="conasems-resultados-") as tmp:
        for i, suite in enumerate(suites, 1):
            result_path = Path(tmp) / f"{i}.json"
            print(f"\n[{i}/{len(suites)}] {suite.name}", flush=True)
            try:
                child = subprocess.run([sys.executable, str(HERE / "suporte_testes.py"),
                                        str(suite), str(result_path)], env=env,
                                       timeout=args.timeout, check=False)
                info = json.loads(result_path.read_text(encoding="utf-8"))
                if (child.returncode == 0) != bool(info["ok"]):
                    raise ValueError("Código de saída divergente.")
                for k in totals:
                    totals[k] += info[k]
                rows.append((suite.name, "OK" if info["ok"] else "FALHOU", info["tests"], info["seconds"]))
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
                print(f"ERRO DE EXECUÇÃO: {exc}", file=sys.stderr)
                totals["infrastructure"] += 1
                rows.append((suite.name, "ERRO", 0, 0))
    print("\n" + "=" * 76)
    print("CONASEMS MENSAGERIA — RESULTADO CONSOLIDADO")
    print("=" * 76)
    print(f"{'Suíte':44} {'Resultado':10} {'Testes':>6} {'Tempo':>10}")
    for name, status, count, seconds in rows:
        print(f"{name:44} {status:10} {count:6d} {seconds:9.3f}s")
    failures = sum(status != "OK" for _, status, _, _ in rows)
    print(f"\nSuítes: {len(rows)} | Aprovadas: {len(rows)-failures} | Não aprovadas: {failures}")
    print(f"Testes: {totals['tests']} | Aprovados: {totals['passed']} | Falhas registradas: {totals['failures']} | Erros registrados: {totals['errors']} | Ignorados: {totals['skipped']}")
    print(f"Falhas esperadas: {totals['expected_failures']} | Sucessos inesperados: {totals['unexpected_successes']} | Erros de infraestrutura: {totals['infrastructure']}")
    if totals["failures"] or totals["errors"]:
        print("Falhas e erros incluem subtestes e inicialização; não são necessariamente testes distintos.")
    print(f"Tempo total: {time.monotonic()-started:.3f}s")
    return 1 if failures else 0

if __name__ == "__main__":
    raise SystemExit(main())
