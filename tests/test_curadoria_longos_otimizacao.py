import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import curadoria_longos


class TestCuradoriaLongosOtimizacao(unittest.TestCase):
    def test_selecionar_metadados_longo_escolhe_melhor_packaging_e_melhor_hook(self):
        dados = {
            "start_hhmmss": "00:10:00",
            "end_hhmmss": "00:20:00",
            "opcoes_packaging": [
                {
                    "title": "Lula anuncia corte de impostos para trabalhadores no Senado",
                    "selo_destaque": "URGENTE",
                    "linha_principal": "LULA ANUNCIA CORTE DE IMPOSTOS",
                    "linha_secundaria": "PARA TRABALHADORES NO SENADO HOJE",
                    "titulo_capa": "CORTES NO SENADO",
                },
                {
                    "title": "Senado vota corte de R$ 70 bi nos juros em 2027?",
                    "selo_destaque": "URGENTE",
                    "linha_principal": "SENADO REAGE:",
                    "linha_secundaria": "QUEM PAGA A CONTA?",
                    "titulo_capa": "SENADO REAGE: QUEM PAGA?",
                },
            ],
            "opcoes_narracao_intro": [
                "Olá, você está no Política Direta. Hoje vamos falar sobre economia no Senado.",
                "Uma mudança de 1% nos juros custa R$ 70 bilhões e pode travar o seu salário em 2027. Veja o que o Senado decidiu agora e por que isso pesa no seu bolso.",
            ],
            "titulo_cartela_l1": "JUROS E ORÇAMENTO",
            "titulo_cartela_l2": "Senado debate impacto de R$ 70 bilhões no seu bolso",
            "resumo_topo_seo": "Senado vota corte de R$ 70 bilhões nos juros em 2027 e debate impacto no salário.",
            "queries_busca": ["senado juros 2027", "corte 70 bilhoes juros", "impacto salario"],
            "tags_seo": ["#juros", "senado federal", "economia brasil", "salário", "orçamento 2027", "brasília"],
            "capitulos": [
                {"timestamp_hhmmss": "00:10:00", "titulo": "Início do debate"},
                {"timestamp_hhmmss": "00:13:00", "titulo": "Custo de R$ 70 bilhões"},
                {"timestamp_hhmmss": "00:17:00", "titulo": "Votação no Senado"},
            ],
            "texto_publicacao": "Debate completo no Senado.\n\nO que você acha?\n\nComente abaixo.",
            "hashtags": "#PolíticaDireta #Senado #Economia #Juros #Brasil",
        }
        meta = curadoria_longos.selecionar_metadados_longo(dados)
        self.assertEqual(meta["linha_principal"], "SENADO REAGE:")
        self.assertGreaterEqual(meta["packaging_score"], 80)
        self.assertFalse(meta["texto_narracao_intro"].startswith("Olá"))
        self.assertGreaterEqual(meta["hook_score"], 72)
        self.assertGreaterEqual(meta["seo_score"], 70)
        self.assertTrue(all(not t.startswith("#") for t in meta["tags_seo"]))
        self.assertEqual(len(meta["capitulos_brutos"]), 3)

    def test_selecionar_metadados_longo_fallback_formato_legado(self):
        dados = {
            "start_hhmmss": "00:05:00",
            "end_hhmmss": "00:15:00",
            "title": "Lula discursa sobre economia em Brasília",
            "titulo_capa": "RECADO DIRETO: 'ECONOMIA REAL'",
            "texto_narracao_intro": "Veja os principais trechos do pronunciamento oficial em Brasília.",
            "titulo_cartela_l1": "ECONOMIA REAL",
            "titulo_cartela_l2": "Pronunciamento oficial em Brasília",
            "selo_destaque": "AO VIVO",
            "linha_principal": "ECONOMIA REAL",
            "linha_secundaria": "O QUE MUDA AGORA",
            "texto_publicacao": "Resumo do discurso.\n\nComente sua opinião.",
            "hashtags": "#PolíticaDireta #Economia #Lula #Brasília #Notícias",
        }
        meta = curadoria_longos.selecionar_metadados_longo(dados)
        self.assertEqual(meta["title"], dados["title"])
        self.assertEqual(meta["capitulos_brutos"], [])
        self.assertIsInstance(meta["packaging_score"], int)
        self.assertIsInstance(meta["hook_score"], int)
        self.assertIsInstance(meta["seo_score"], int)

    def test_curar_e_renderizar_longo_calcula_capitulos_com_offset_real_do_render(self):
        payload = {
            "start_hhmmss": "00:10:00",
            "end_hhmmss": "00:20:00",
            "opcoes_packaging": [
                {
                    "title": "Senado vota corte de R$ 70 bi nos juros em 2027?",
                    "selo_destaque": "URGENTE",
                    "linha_principal": "SENADO REAGE:",
                    "linha_secundaria": "QUEM PAGA A CONTA?",
                    "titulo_capa": "SENADO REAGE: QUEM PAGA?",
                }
            ],
            "opcoes_narracao_intro": [
                "Uma mudança de 1% nos juros custa R$ 70 bilhões e pode travar o seu salário em 2027. Veja o que o Senado decidiu."
            ],
            "titulo_cartela_l1": "JUROS E ORÇAMENTO",
            "titulo_cartela_l2": "Senado debate impacto de R$ 70 bilhões",
            "resumo_topo_seo": "Senado vota corte de R$ 70 bilhões nos juros em 2027.",
            "queries_busca": ["senado juros 2027", "corte 70 bilhoes"],
            "tags_seo": ["senado", "juros", "economia", "orçamento", "salário", "brasília"],
            "capitulos": [
                {"timestamp_hhmmss": "00:10:00", "titulo": "Início do debate"},
                {"timestamp_hhmmss": "00:13:00", "titulo": "Custo de R$ 70 bilhões"},
                {"timestamp_hhmmss": "00:17:00", "titulo": "Votação no Senado"},
            ],
            "texto_publicacao": "Debate completo no Senado.",
            "hashtags": "#PolíticaDireta #Senado #Economia #Juros #Brasil",
        }
        fake_resp = SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))
        fake_model = SimpleNamespace(generate_content=lambda prompt: fake_resp)
        salvos = []

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vid = tmp / "20261201_abc12345678_senado.mp4"
            srt = tmp / "20261201_abc12345678_senado.srt"
            vid.write_bytes(b"0")
            srt.write_text("1\n00:10:00,000 --> 00:10:05,000\nDebate.\n", encoding="utf-8")

            with patch.object(curadoria_longos, "TEMP_DIR", tmp), \
                 patch.object(curadoria_longos, "OUTPUT_DIR", tmp / "out"), \
                 patch.object(curadoria_longos, "_duracao_video_segundos", return_value=1500.0), \
                 patch.object(curadoria_longos.manifesto, "carregar", return_value=[]), \
                 patch.object(curadoria_longos.manifesto, "salvar", side_effect=lambda x: salvos.append(list(x))), \
                 patch.object(curadoria_longos.genai, "GenerativeModel", return_value=fake_model), \
                 patch.object(
                     curadoria_longos.render_longo,
                     "renderizar_video_longo_com_metadados",
                     return_value={
                         "video_path": tmp / "out" / "longo_abc12345678_auto.mp4",
                         "offset_conteudo_seg": 28.0,
                         "duracao_total_seg": 628.0,
                     },
                 ), \
                 patch.object(curadoria_longos.gerar_thumbnail_longo, "gerar_thumbnail_longo", return_value=tmp / "out" / "thumb.jpg"), \
                 patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}):
                gerados = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=False)

        self.assertEqual(gerados, 1)
        self.assertEqual(len(salvos), 1)
        tarefa = salvos[0][0]
        self.assertTrue(tarefa["capitulos_validos"])
        self.assertTrue(tarefa["capitulos_texto"].startswith("00:00 Abertura e contexto"))
        self.assertIn("00:28 Início do debate", tarefa["capitulos_texto"])
        self.assertIn("packaging_score", tarefa)
        self.assertIn("hook_score", tarefa)
        self.assertIn("seo_score", tarefa)
        self.assertIn("tags_seo", tarefa)
        self.assertIn("resumo_topo_seo", tarefa)


if __name__ == "__main__":
    unittest.main()
