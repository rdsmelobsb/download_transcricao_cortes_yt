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

    def test_corrigir_metadados_video_youtube_atualiza_api_e_manifesto(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        class FakeVideosApi:
            def __init__(self):
                self.updated_body = None

            def list(self, part, id):
                class Req:
                    def execute(self_inner):
                        return {
                            "items": [
                                {
                                    "id": id,
                                    "snippet": {
                                        "title": "IMPOSTO SELETIVO: Não há aumento generalizado de impostos em 2017 #Shorts",
                                        "description": "Entenda como funcionará a partir de 2017.",
                                        "categoryId": "25",
                                        "tags": ["Imposto Seletivo", "2017"],
                                    },
                                }
                            ]
                        }
                return Req()

            def update(self, part, body):
                self.updated_body = body

                class Req:
                    def execute(self_inner):
                        return body

                return Req()

        videos_api = FakeVideosApi()
        fake_yt = type("FakeYT", (), {"videos": lambda self: videos_api})()

        with tempfile.TemporaryDirectory() as tmpdir:
            manifesto_path = Path(tmpdir) / "tarefas_corte.json"
            manifesto_path.write_text(
                json.dumps(
                    [
                        {
                            "id": "hpLExUNxpvU_1",
                            "youtube_video_id": "qZGBwSb2Mp0",
                            "title": "IMPOSTO SELETIVO: Não há aumento generalizado de impostos em 2017",
                            "texto_publicacao": "Funcionará a partir de 2017.",
                            "status": "publicado",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with (
                patch.object(publicar_youtube.manifesto, "TEMP_DIR", Path(tmpdir)),
                patch.object(publicar_youtube.manifesto, "MANIFESTO_FILE", manifesto_path),
            ):
                res_sim = publicar_youtube.corrigir_metadados_video_youtube(
                    "qZGBwSb2Mp0", [("2017", "2027")], simular=True, youtube_service=fake_yt
                )
                self.assertTrue(res_sim["simulado"])
                self.assertIsNone(videos_api.updated_body)

                res_real = publicar_youtube.corrigir_metadados_video_youtube(
                    "qZGBwSb2Mp0", [("2017", "2027")], simular=False, youtube_service=fake_yt
                )
                self.assertTrue(res_real["api_atualizado"])
                self.assertIn("2027", videos_api.updated_body["snippet"]["title"])
                self.assertNotIn("2017", videos_api.updated_body["snippet"]["title"])
                self.assertIn("2027", videos_api.updated_body["snippet"]["description"])
                self.assertEqual(videos_api.updated_body["snippet"]["categoryId"], "25")

                salvo = json.loads(manifesto_path.read_text(encoding="utf-8"))
                self.assertIn("2027", salvo[0]["title"])
                self.assertIn("2027", salvo[0]["texto_publicacao"])

    def test_descricao_short_com_ponte_longo_nao_contem_setas_ascii_nem_brackets(self):
        longo = {
            "id": "longo_ponte_1",
            "tipo": "longo",
            "status": "publicado",
            "youtube_video_id": "LONGO_ID_123",
            "video_path": "20260401_abcdefghijk_debate.mp4",
            "title": "Análise completa -> Senado <2027>",
        }
        short = {
            "id": "short_ponte_1",
            "tipo": "short",
            "video_path": "20260401_abcdefghijk_debate.mp4",
            "resumo_topo_seo": "Resumo topo -> impacto <tag> > tudo.",
            "texto_publicacao": "Corpo do short -> detalhe <script> > fim.",
            "hashtags": "#PolíticaDireta #Economia",
        }
        desc = publicar_youtube.formatar_descricao_completa(short, tarefas_manifesto=[longo, short])
        self.assertNotIn("<", desc)
        self.assertNotIn(">", desc)
        self.assertNotIn("->", desc)
        self.assertIn("→ https://youtu.be/LONGO_ID_123", desc)
        self.assertLessEqual(len(desc.encode("utf-8")), 4900)

    def test_descricao_longo_sanitiza_caracteres_proibidos(self):
        tarefa = {
            "id": "longo_san_1",
            "tipo": "longo",
            "resumo_topo_seo": "Senado vota -> corte <urgente> > 2027.",
            "capitulos_texto": "00:00 Abertura -> contexto\n01:00 Debate <fiscal> > 2027",
            "texto_publicacao": "Debate completo -> impacto <tag> > fim.",
            "hashtags": "#PolíticaDireta #Economia",
        }
        desc = publicar_youtube.formatar_descricao_completa(tarefa)
        self.assertNotIn("<", desc)
        self.assertNotIn(">", desc)
        self.assertNotIn("->", desc)
        self.assertIn("t.me/promosgeektech", desc)
        self.assertIn("📌 CAPÍTULOS:", desc)
        self.assertIn("00:00 Abertura → contexto", desc)
        self.assertNotIn("#Shorts", desc)
        self.assertLessEqual(len(desc.encode("utf-8")), 4900)

        idx_topo = desc.index("Senado vota → corte")
        idx_cta = desc.index("t.me/promosgeektech")
        idx_cap = desc.index("📌 CAPÍTULOS:")
        idx_corpo = desc.index("Debate completo → impacto")
        idx_tags = desc.index("#PolíticaDireta")
        self.assertLess(idx_topo, idx_cta)
        self.assertLess(idx_cta, idx_cap)
        self.assertLess(idx_cap, idx_corpo)
        self.assertLess(idx_corpo, idx_tags)

    def test_corrigir_metadados_video_youtube_sanitiza_descricao(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        class FakeVideosApi:
            def __init__(self):
                self.updated_body = None

            def list(self, part, id):
                class Req:
                    def execute(self_inner):
                        return {
                            "items": [
                                {
                                    "id": id,
                                    "snippet": {
                                        "title": "Titulo em 2017 #Shorts",
                                        "description": "Detalhes 2017 -> impacto <tag> > tudo.",
                                        "categoryId": "25",
                                        "tags": ["Teste"],
                                    },
                                }
                            ]
                        }
                return Req()

            def update(self, part, body):
                self.updated_body = body

                class Req:
                    def execute(self_inner):
                        return body

                return Req()

        videos_api = FakeVideosApi()
        fake_yt = type("FakeYT", (), {"videos": lambda self: videos_api})()

        with tempfile.TemporaryDirectory() as tmpdir:
            manifesto_path = Path(tmpdir) / "tarefas_corte.json"
            manifesto_path.write_text("[]", encoding="utf-8")
            with (
                patch.object(publicar_youtube.manifesto, "TEMP_DIR", Path(tmpdir)),
                patch.object(publicar_youtube.manifesto, "MANIFESTO_FILE", manifesto_path),
            ):
                res = publicar_youtube.corrigir_metadados_video_youtube(
                    "vidSan123", [("2017", "2027")], simular=False, youtube_service=fake_yt
                )
                self.assertTrue(res["api_atualizado"])
                desc_enviada = videos_api.updated_body["snippet"]["description"]
                self.assertNotIn("<", desc_enviada)
                self.assertNotIn(">", desc_enviada)
                self.assertNotIn("->", desc_enviada)
                self.assertIn("2027 → impacto", desc_enviada)


if __name__ == "__main__":
    unittest.main()
