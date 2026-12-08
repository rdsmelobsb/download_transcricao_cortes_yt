import unittest

import validador_packaging as vp


class TestValidadorPackagingLongo(unittest.TestCase):
    def test_avaliar_packaging_longo_complementar_score_alto(self):
        res = vp.avaliar_packaging_longo(
            title="Senado vota corte de R$ 70 bi nos juros em 2027",
            linha_principal="SENADO REAGE:",
            linha_secundaria="QUEM PAGA A CONTA?",
            selo_destaque="URGENTE",
        )
        self.assertGreaterEqual(res["score"], 85)
        codigos = {c for c, _ in res["alertas"]}
        self.assertNotIn("duplicado", codigos)
        self.assertNotIn("thumb-longa", codigos)

    def test_avaliar_packaging_longo_penaliza_duplicacao_e_thumb_longa(self):
        res = vp.avaliar_packaging_longo(
            title="Lula anuncia corte de impostos para trabalhadores no Senado",
            linha_principal="LULA ANUNCIA CORTE DE IMPOSTOS",
            linha_secundaria="PARA TRABALHADORES NO SENADO HOJE",
        )
        codigos = {c for c, _ in res["alertas"]}
        self.assertIn("duplicado", codigos)
        self.assertIn("thumb-longa", codigos)
        self.assertLess(res["score"], 70)

    def test_avaliar_packaging_longo_checa_truncamento_60_e_100(self):
        t_105 = "A" * 105
        res_105 = vp.avaliar_packaging_longo(t_105, "SENADO:", "DECISÃO")
        self.assertIn("tamanho", {c for c, _ in res_105["alertas"]})

        t_68 = "Senado debate proposta de isencao do imposto de renda para workers"
        self.assertGreater(len(t_68), 60)
        res_68 = vp.avaliar_packaging_longo(t_68, "NOVA REGRA:", "VEJA O IMPACTO")
        self.assertIn("desktop", {c for c, _ in res_68["alertas"]})

    def test_selecionar_melhor_packaging_longo_escolhe_vencedor(self):
        opcoes = [
            {
                "title": "Lula anuncia corte de impostos para trabalhadores no Senado",
                "linha_principal": "LULA ANUNCIA CORTE DE IMPOSTOS",
                "linha_secundaria": "PARA TRABALHADORES NO SENADO HOJE",
            },
            {
                "title": "Veja o que aconteceu hoje na votação",
                "linha_principal": "INCRÍVEL",
                "linha_secundaria": "SURREAL",
            },
            {
                "title": "Senado vota corte de R$ 70 bi nos juros em 2027?",
                "linha_principal": "SENADO REAGE:",
                "linha_secundaria": "QUEM PAGA A CONTA?",
            },
        ]
        vencedor, avaliacao = vp.selecionar_melhor_packaging_longo(opcoes)
        self.assertEqual(vencedor["linha_principal"], "SENADO REAGE:")
        self.assertGreaterEqual(avaliacao["score"], 85)

    def test_avaliar_packaging_longo_alerta_sensacionalismo_nas_linhas(self):
        res = vp.avaliar_packaging_longo(
            title="Senado vota corte de R$ 70 bi nos juros em 2027?",
            linha_principal="URGENTE: SENADO REAGE",
            linha_secundaria="AO VIVO EM BRASÍLIA",
        )
        codigos = {c for c, _ in res["alertas"]}
        self.assertIn("sensacionalismo", codigos)


if __name__ == "__main__":
    unittest.main()
