"""Regressão do formato CSV, proteção de fórmulas e limites por tipo."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import csv
import io
import unittest
from unittest.mock import patch

from conasems.mensageria.services.csv_safety import safe_cell, bounded_csv
from conasems.mensageria.services import contact_quality_batch as quality
from conasems.mensageria.exceptions import MensageriaError


class Tests(unittest.TestCase):
    def test_prefixes(self):
        for value in ("=1", "+1", "-1", "@x", "\ttext", "\ntext", "\rtext",
                      "\ufeff ＝1", "\u200b＠x", "\u00a0＋1", "\x00-1", "\ufeff\ntext"):
            with self.subTest(value=value):
                self.assertEqual(safe_cell(value), "'" + value)
        for value in ("Maria", "55", "R$ 1,00", "1+1", 123, -1):
            self.assertEqual(safe_cell(value), value)

    def test_delimiters_and_newlines(self):
        value = 'texto;"\n=1, fim'
        for delimiter in (";", ","):
            payload,n=bounded_csv(["Nome","Descrição"],[[value,"＝1"]],
                                  max_rows=1,max_bytes=1000,delimiter=delimiter)
            self.assertEqual(n,1)
            self.assertEqual(list(csv.reader(io.StringIO(payload.decode("utf-8-sig")),
                                             delimiter=delimiter))[1],[value,"'＝1"])

    def test_counts_and_utf8(self):
        with self.assertRaises(ValueError):
            bounded_csv(["A"],[[1],[2]],max_rows=1,max_bytes=100)
        with self.assertRaises(ValueError):
            bounded_csv(["é"],[],max_rows=1,max_bytes=6)
        payload,n=bounded_csv(["A"],[["é"]],max_rows=1,max_bytes=10)
        self.assertEqual(len(payload),10)
        self.assertEqual(n,1)

    def test_quality_csv_compatible_and_bounded(self):
        payload=quality.csv_bytes(["nome","telefone"],[["\u200b=1","5561999999999"]])
        self.assertEqual(list(csv.reader(io.StringIO(payload.decode("utf-8-sig")),delimiter=";"))[1],
                         ["'\u200b=1","5561999999999"])
        with patch.object(quality,"MAX_BYTES",10):
            with self.assertRaises(MensageriaError):
                quality.csv_bytes(["nome"],[["muito texto"]])
