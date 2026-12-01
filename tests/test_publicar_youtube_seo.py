import unittest

import publicar_kwai
import publicar_youtube


class TestPublicarYoutubeSeo(unittest.TestCase):
    def test_descricao_longo_tem_topo_cta_telegram_capitulos_corpo_hashtags_nessa_ordem(self):
        tarefa = {
            "id": "longo_abc_1",
            "tipo": "longo",
            "resumo_topo_seo": "Senado vota corte de R$ 70 bilhões nos juros em 2027.",
            "capitulos_texto": "00:00 Abertura e contexto\n00:25 Debate fiscal\n03:10 Votação",
            "texto_publicacao": "Debate completo sobre o impacto fiscal.\n\nO que você acha?",
            "hashtags": "#PolíticaDireta #Senado #Economia",
        }
        desc = publicar_youtube.formatar_descricao_completa(tarefa)
        self.assertIn("t.me/promosgeektech", desc)
        self.assertNotIn("#Shorts", desc)
        idx_topo = desc.index(tarefa["resumo_topo_seo"])
        idx_cta = desc.index("t.me/promosgeektech")
        idx_cap = desc.index("00:00 Abertura e contexto")
        idx_corpo = desc.index("Debate completo sobre o impacto fiscal.")
        idx_tags = desc.index("#PolíticaDireta")
        self.assertLess(idx_topo, idx_cta)
        self.assertLess(idx_cta, idx_cap)
        self.assertLess(idx_cap, idx_corpo)
        self.assertLess(idx_corpo, idx_tags)

    def test_descricao_short_nao_tem_telegram_nem_capitulos_e_mantem_shorts(self):
        tarefa = {
            "id": "abc_1",
            "resumo_topo_seo": "Senado aprova lista do imposto seletivo.",
            "capitulos_texto": "00:00 Abertura\n00:20 Meio\n00:40 Fim",
            "texto_publicacao": "Corpo do short.",
            "hashtags": "#PolíticaDireta #Economia",
        }
        desc = publicar_youtube.formatar_descricao_completa(tarefa)
        self.assertNotIn("t.me/promosgeektech", desc)
        self.assertNotIn("CAPÍTULOS", desc)
        self.assertIn("#Shorts", desc)

    def test_descricao_retrocompativel_com_tarefa_legada(self):
        short_legado = {
            "id": "leg_1",
            "titulo_capa": "URGENTE: 'TESTE'",
            "texto_publicacao": "Texto legado.",
            "hashtags": "#PolíticaDireta #Brasil",
        }
        longo_legado = {
            "id": "longo_leg_1",
            "tipo": "longo",
            "titulo_capa": "AO VIVO",
            "texto_publicacao": "Texto longo legado.",
            "hashtags": "#PolíticaDireta #Senado",
        }
        self.assertIn("Texto legado.", publicar_youtube.formatar_descricao_completa(short_legado))
        desc_longo = publicar_youtube.formatar_descricao_completa(longo_legado)
        self.assertIn("Texto longo legado.", desc_longo)
        self.assertIn("t.me/promosgeektech", desc_longo)

    def test_montar_tags_youtube_respeita_limite_15_tags_e_480_chars(self):
        tags_longas = [f"tag_de_desambiguacao_muito_longa_numero_{i}" for i in range(25)]
        tarefa = {
            "id": "abc_1",
            "tags_seo": tags_longas,
            "hashtags": "#PolíticaDireta #Senado #Economia #Brasil #Notícias",
        }
        tags = publicar_youtube.montar_tags_youtube(tarefa)
        self.assertLessEqual(len(tags), 15)
        self.assertTrue(all(not t.startswith("#") for t in tags))
        total = sum(len(t) for t in tags) + max(0, len(tags) - 1)
        self.assertLessEqual(total, 480)
        chaves = [t.lower() for t in tags]
        self.assertEqual(len(chaves), len(set(chaves)))

    def test_construir_url_youtube_diferencia_longo_e_short(self):
        self.assertEqual(
            publicar_youtube.construir_url_youtube("abc123", eh_longo=True),
            "https://youtube.com/watch?v=abc123",
        )
        self.assertEqual(
            publicar_youtube.construir_url_youtube("abc123", eh_longo=False),
            "https://youtube.com/shorts/abc123",
        )

    def test_kwai_nao_vaza_campos_youtube_seo(self):
        tarefa = {
            "id": "abc_1",
            "title": "Imposto Seletivo no Senado",
            "titulo_capa": "NO SEU BOLSO: '5 PRODUTOS!'",
            "resumo_topo_seo": "Senado aprova lista do imposto seletivo.",
            "capitulos_texto": "00:00 Abertura\n00:20 Meio",
            "texto_publicacao": 'Senado aprovou. "Isso pesa no bolso."\n\nComente.',
            "hashtags": "#PolíticaDireta #Economia #Senado #Brasil #Notícias",
        }
        legenda = publicar_kwai.formatar_legenda_kwai(tarefa)
        self.assertNotIn("t.me/promosgeektech", legenda)
        self.assertNotIn("00:00", legenda)
        self.assertIn("#MathildaNews", legenda)


if __name__ == "__main__":
    unittest.main()
