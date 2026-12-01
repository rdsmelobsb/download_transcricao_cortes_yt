import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import analisar_srt
import manifesto


class TestAnalisarSrtSeo(unittest.TestCase):
    def test_manifesto_persiste_campos_seo_extras(self):
        corte = {
            "horario_sugerido": "11:30",
            "nome": "Imposto Seletivo Senado",
            "title": "Imposto Seletivo: veja os 5 produtos que vão encarecer",
            "start": 10.0,
            "end": 65.0,
            "titulo_capa": "NO SEU BOLSO: '5 PRODUTOS!'",
            "texto_publicacao": "Resumo do corte.",
            "hashtags": "#PolíticaDireta #Economia #Senado #Impostos #Brasil",
            "resumo_topo_seo": "Senado define lista do imposto seletivo na reforma tributária.",
            "queries_busca": ["imposto seletivo produtos", "reforma tributaria senado", "imposto do pecado"],
            "tags_seo": ["imposto seletivo", "reforma tributária", "senado federal"],
            "seo_score": 92,
        }
        novas, _ = manifesto.substituir_cortes_do_video([], "20261201_abc12345678_video.mp4", [corte])
        self.assertEqual(len(novas), 1)
        item = novas[0]
        self.assertEqual(item["resumo_topo_seo"], corte["resumo_topo_seo"])
        self.assertEqual(item["queries_busca"], corte["queries_busca"])
        self.assertEqual(item["tags_seo"], corte["tags_seo"])
        self.assertEqual(item["seo_score"], 92)

    def test_analisar_srt_enriquece_e_valida_seo_com_mock_gemini(self):
        payload = [
            {
                "ordem": 1,
                "horario_sugerido": "11:30",
                "nota_afinidade": 90,
                "categoria_editorial": "ECONOMIA_BOLSO",
                "justificativa_afinidade": "Impacto direto no bolso.",
                "nome": "Imposto Seletivo",
                "title": "Imposto Seletivo: veja os 5 produtos que vão encarecer",
                "start": 10.0,
                "end": 65.0,
                "titulo_capa": "NO SEU BOLSO: '5 PRODUTOS!'",
                "texto_publicacao": "Senado aprovou a lista hoje.\n\nCitação.\n\nFecho.\n\nComente!",
                "hashtags": "#PolíticaDireta #Economia #Senado #Impostos #Brasil",
                "resumo_topo_seo": "Senado aprova lista do imposto seletivo na reforma tributária e define produtos.",
                "queries_busca": [
                    "imposto seletivo produtos",
                    "reforma tributaria senado",
                    "o que encarece imposto",
                ],
                "tags_seo": [
                    "#imposto seletivo", "imposto seletivo", "reforma tributária",
                    "senado federal", "economia", "brasília",
                ],
            }
        ]
        fake_resp = SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))
        fake_model = SimpleNamespace(generate_content=lambda prompt: fake_resp)

        with tempfile.TemporaryDirectory() as tmpdir:
            srt_path = Path(tmpdir) / "20261201_abc12345678_teste.srt"
            srt_path.write_text("1\n00:00:10,000 --> 00:01:05,000\nTexto de teste.\n", encoding="utf-8")
            with patch.object(analisar_srt.genai, "GenerativeModel", return_value=fake_model):
                cortes = analisar_srt.analisar_srt_com_gemini(srt_path)

        self.assertEqual(len(cortes), 1)
        c = cortes[0]
        self.assertIn("resumo_topo_seo", c)
        self.assertIn("queries_busca", c)
        self.assertIn("tags_seo", c)
        self.assertIn("seo_score", c)
        self.assertTrue(all(not t.startswith("#") for t in c["tags_seo"]))
        self.assertEqual(len(c["tags_seo"]), 5)  # duplicata removida
        self.assertIsInstance(c["seo_score"], int)

    def test_analisar_srt_fallback_quando_gemini_omite_campos_seo(self):
        payload = [
            {
                "ordem": 1,
                "horario_sugerido": "11:30",
                "nota_afinidade": 85,
                "categoria_editorial": "POLITICA_BRASILIA",
                "justificativa_afinidade": "Pauta relevante.",
                "nome": "Corte Legado",
                "title": "Senado vota projeto importante hoje",
                "start": 10.0,
                "end": 65.0,
                "titulo_capa": "URGENTE: 'VOTAÇÃO HOJE!'",
                "texto_publicacao": "Primeiro parágrafo de contexto.\n\nSegundo parágrafo.",
                "hashtags": "#PolíticaDireta #Senado #Brasil #Política #Notícias",
            }
        ]
        fake_resp = SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))
        fake_model = SimpleNamespace(generate_content=lambda prompt: fake_resp)

        with tempfile.TemporaryDirectory() as tmpdir:
            srt_path = Path(tmpdir) / "20261201_abc12345678_legado.srt"
            srt_path.write_text("1\n00:00:10,000 --> 00:01:05,000\nTexto.\n", encoding="utf-8")
            with patch.object(analisar_srt.genai, "GenerativeModel", return_value=fake_model):
                cortes = analisar_srt.analisar_srt_com_gemini(srt_path)

        self.assertEqual(len(cortes), 1)
        c = cortes[0]
        self.assertEqual(c["resumo_topo_seo"], "Primeiro parágrafo de contexto.")
        self.assertEqual(c["tags_seo"], [])
        self.assertEqual(c["queries_busca"], [])
        self.assertIsInstance(c["seo_score"], int)

    def test_prompt_politica_direta_contem_chaves_seo(self):
        texto = Path("prompts/politica_direta.md").read_text(encoding="utf-8")
        self.assertIn("resumo_topo_seo", texto)
        self.assertIn("queries_busca", texto)
        self.assertIn("tags_seo", texto)


if __name__ == "__main__":
    unittest.main()
