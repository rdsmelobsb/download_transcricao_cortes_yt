import unittest

import otimizador_youtube_ptbr as opt


class TestOtimizadorYoutubePtbr(unittest.TestCase):
    def test_formatar_mmss(self):
        self.assertEqual(opt.formatar_mmss(0), "00:00")
        self.assertEqual(opt.formatar_mmss(65.4), "01:05")
        self.assertEqual(opt.formatar_mmss(3661), "1:01:01")

    def test_limpar_tags_seo_remove_hashtag_deduplica_e_respeita_limites(self):
        tags_raw = [
            "#Lula", "lula", "#PolíticaDireta", "Política Direta", "INSS",
            "salário mínimo 2027", "aposentadoria", "previdência social",
            "benefício do INSS", "reajuste salarial", "Congresso Nacional",
            "Senado Federal", "Câmara dos Deputados", "economia brasileira",
            "imposto de renda", "isenção IR", "reforma tributária",
            "Brasília hoje", "notícias políticas", "trabalhador brasileiro",
        ]
        limpas = opt.limpar_tags_seo(tags_raw, max_tags=15, max_chars_total=480)
        self.assertLessEqual(len(limpas), 15)
        self.assertTrue(all(not t.startswith("#") for t in limpas))
        # Deduplicação case-insensitive
        chaves = [t.lower() for t in limpas]
        self.assertEqual(len(chaves), len(set(chaves)))
        # Soma total <= 480
        total_chars = sum(len(t) for t in limpas) + max(0, len(limpas) - 1)
        self.assertLessEqual(total_chars, 480)

    def test_validar_seo_youtube_query_test_passa_e_falha(self):
        bom = opt.validar_seo_youtube(
            title="Imposto Seletivo: veja os 5 produtos que vão encarecer no Brasil",
            descricao_topo="Senado aprova lista do imposto seletivo na reforma tributária e define novos produtos.",
            queries_busca=[
                "imposto seletivo produtos",
                "reforma tributaria senado",
                "o que encarece imposto",
            ],
            tags_seo=[
                "imposto seletivo", "reforma tributária", "senado federal",
                "imposto do pecado", "produtos mais caros", "economia brasil",
                "congresso nacional", "impostos 2027", "bolso do trabalhador", "brasília",
            ],
            eh_longo=True,
        )
        self.assertGreaterEqual(bom["queries_cobertas"], 2)
        self.assertGreaterEqual(bom["score"], 75)
        self.assertEqual(len(bom["tags_limpas"]), 10)

        ruim = opt.validar_seo_youtube(
            title="Veja o que aconteceu hoje",
            descricao_topo="",
            queries_busca=[
                "imposto seletivo produtos",
                "reforma tributaria senado",
                "o que encarece imposto",
            ],
            tags_seo=[],
            eh_longo=False,
        )
        self.assertEqual(ruim["queries_cobertas"], 0)
        self.assertLess(ruim["score"], 60)
        codigos = {cod for cod, _ in ruim["alertas"]}
        self.assertIn("topo", codigos)
        self.assertIn("query", codigos)

    def test_construir_e_validar_capitulos_com_offset_valido(self):
        res = opt.construir_e_validar_capitulos(
            capitulos_brutos=[
                {"timestamp_hhmmss": "00:10:00", "titulo": "Início do discurso"},
                {"timestamp_hhmmss": "00:12:30", "titulo": "Impacto no salário mínimo"},
                {"timestamp_hhmmss": "00:15:00", "titulo": "Cobrança ao Banco Central"},
            ],
            inicio_bloco_seg=600.0,
            duracao_total_video_seg=600.0,
            offset_abertura_seg=25.0,
            titulo_abertura="Abertura e contexto",
        )
        self.assertTrue(res["valido"])
        self.assertEqual(len(res["capitulos"]), 4)
        self.assertEqual(res["capitulos"][0]["timestamp"], "00:00")
        self.assertEqual(res["capitulos"][1]["timestamp"], "00:25")
        self.assertEqual(res["capitulos"][2]["timestamp"], "02:55")
        self.assertEqual(res["capitulos"][3]["timestamp"], "05:25")
        self.assertTrue(res["bloco_texto"].startswith("00:00 Abertura e contexto"))

    def test_construir_e_validar_capitulos_descarta_menores_que_10s_e_invalida_se_menos_de_3(self):
        res = opt.construir_e_validar_capitulos(
            capitulos_brutos=[
                {"offset_seg": 0.0, "titulo": "Ponto A"},
                {"offset_seg": 4.0, "titulo": "Ponto B muito perto"},
                {"offset_seg": 495.0, "titulo": "Ponto C perto do fim"},
            ],
            inicio_bloco_seg=0.0,
            duracao_total_video_seg=500.0,
            offset_abertura_seg=25.0,
        )
        self.assertFalse(res["valido"])
        self.assertEqual(res["bloco_texto"], "")
        self.assertTrue(bool(res["motivo_invalido"]))

    def test_avaliar_hook_narracao_ptbr_penaliza_cliche_e_premia_especificidade(self):
        cliche = (
            "Olá, você está no Política Direta. Hoje vamos falar de política no Brasil. "
            "Se inscreva no canal."
        )
        res_cliche = opt.avaliar_hook_narracao_ptbr(cliche)
        self.assertLess(res_cliche["score"], 55)
        self.assertTrue(any("cliche" in a.lower() for a in res_cliche["alertas"]))

        forte = (
            "Uma mudança de 1% nos juros custa R$ 70 bilhões e pode travar o seu salário em 2027. "
            "Veja o que o Senado decidiu agora e por que isso pesa no seu bolso."
        )
        res_forte = opt.avaliar_hook_narracao_ptbr(forte)
        self.assertGreaterEqual(res_forte["score"], 72)
        self.assertEqual(res_forte["faixa"], "FORTE")

    def test_selecionar_melhor_narracao_ptbr_escolhe_maior_score(self):
        cliche = "Olá, você está no Política Direta. Hoje vamos falar de política."
        forte = (
            "Uma mudança de 1% nos juros custa R$ 70 bilhões e pode travar o seu salário em 2027. "
            "Veja o que o Senado decidiu agora e por que isso pesa no seu bolso."
        )
        escolhida, avaliacao = opt.selecionar_melhor_narracao_ptbr([cliche, forte])
        self.assertEqual(escolhida, forte)
        self.assertGreaterEqual(avaliacao["score"], 72)


if __name__ == "__main__":
    unittest.main()
