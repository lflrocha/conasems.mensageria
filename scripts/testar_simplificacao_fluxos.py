"""Política administrativa; nenhuma conexão com Meta ou dados reais."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import unittest
from conasems.mensageria.exceptions import MensageriaError
from conasems.mensageria.services.operation_notes import (
    campaign_note, reason_mode, confirmation_required, operation_note, billing_note,
)

class Tests(unittest.TestCase):
    def test_routine_actions(self):
        for action in ("approve","reopen","schedule","dequeue","resume","finish"):
            self.assertEqual(reason_mode(action),"hidden")
            self.assertTrue(campaign_note(action,""))
        self.assertEqual(reason_mode("pause"),"optional")
        self.assertTrue(campaign_note("pause","",collection=True))
        self.assertEqual(campaign_note("pause","  revisão  "),"revisão")

    def test_cancel_and_confirmations(self):
        for collection in (True,False):
            with self.assertRaises(MensageriaError):
                campaign_note("cancel"," ",collection=collection)
            self.assertEqual(campaign_note("cancel","Erro na base",collection=collection),"Erro na base")
        for action in ("schedule","resume","cancel","finish"):
            self.assertTrue(confirmation_required(action))
        for action in ("approve","reopen","dequeue","pause"):
            self.assertFalse(confirmation_required(action))

    def test_observations(self):
        self.assertEqual(operation_note("","Distribuição"),"Distribuição")
        with self.assertRaises(MensageriaError):
            operation_note("x"*1001,"Padrão",limit=1000)
        self.assertEqual(billing_note("",0,False),"Fechamento mensal sem divergência.")
        for difference,revision in ((1,False),(-1,False),(0,True)):
            with self.assertRaises(MensageriaError):
                billing_note("",difference,revision)
            self.assertEqual(billing_note("Conferido",difference,revision),"Conferido")

