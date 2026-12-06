import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import analisar_srt
import manifesto


class TestSaneamentoManifesto(unittest.TestCase):
    def test_sanear_orfaos_renderizados_remove_apenas_orfaos_sem_midia_e_sem_origem(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            temp_dir = base / "temp"
            out_dir = base / "cortes_prontos"
            temp_dir.mkdir()
            out_dir.mkdir()

            corte_valido = out_dir / "corte_ok_1_v.mp4"
            corte_valido.write_bytes(b"123")
            origem_ativa = temp_dir / "20261205_orig_video.mp4"
            origem_ativa.write_bytes(b"456")

            tarefas = [
                # Órfão puro: renderizado, sem yt, sem .mp4, sem vídeo de origem
                {
                    "id": "orfao_1",
                    "status": manifesto.STATUS_RENDERIZADO,
                    "video_path": "inexistente.mp4",
                    "arquivo_final": "cortes_prontos/corte_1_inexistente.mp4",
                },
                # Renderizado válido (arquivo final existe) -> preservar
                {
                    "id": "ok_1",
                    "status": manifesto.STATUS_RENDERIZADO,
                    "video_path": "inexistente.mp4",
                    "arquivo_final": f"cortes_prontos/{corte_valido.name}",
                },
                # Renderizado cujo vídeo original ainda existe em temp/ (pode ser re-renderizado) -> preservar
                {
                    "id": "rerend_1",
                    "status": manifesto.STATUS_RENDERIZADO,
                    "video_path": origem_ativa.name,
                    "arquivo_final": "cortes_prontos/corte_rerend_1_v.mp4",
                },
                # Renderizado mas já com youtube_video_id -> preservar
                {
                    "id": "com_yt_1",
                    "status": manifesto.STATUS_RENDERIZADO,
                    "youtube_video_id": "yt123",
                    "video_path": "inexistente.mp4",
                    "arquivo_final": "cortes_prontos/nao_existe.mp4",
                },
                # Outros status (publicado, pendente, expirado_timing) -> preservar
                {"id": "pub_1", "status": manifesto.STATUS_PUBLICADO, "video_path": "inexistente.mp4"},
                {"id": "pend_1", "status": manifesto.STATUS_PENDENTE, "video_path": "inexistente.mp4"},
                {"id": "exp_1", "status": manifesto.STATUS_EXPIRADO, "video_path": "inexistente.mp4"},
            ]

            limpas, removidas = manifesto.sanear_orfaos_renderizados(
                tarefas, base_dir=base, output_dir=out_dir, temp_dir=temp_dir
            )

            self.assertEqual([t["id"] for t in removidas], ["orfao_1"])
            self.assertEqual(
                [t["id"] for t in limpas],
                ["ok_1", "rerend_1", "com_yt_1", "pub_1", "pend_1", "exp_1"],
            )

    def test_novo_criterio_minimo_afinidade_85_descarta_80_e_aprova_85(self):
        self.assertEqual(analisar_srt.NOTA_AFINIDADE_MINIMA, 85)

        payload = [
            {
                "ordem": 1,
                "horario_sugerido": "11:30",
                "nota_afinidade": 80,
                "categoria_editorial": "POLITICA_BRASILIA",
                "justificativa_afinidade": "Abaixo da nova régua.",
                "nome": "Corte Fraco",
                "title": "Comissão discute regra geral sem impacto imediato",
                "start": 10.0,
                "end": 65.0,
                "titulo_capa": "DEBATE: REGRA GERAL",
                "texto_publicacao": "Texto.",
                "hashtags": "#PolíticaDireta #Brasília #Congresso #Brasil #Notícias",
            },
            {
                "ordem": 2,
                "horario_sugerido": "17:30",
                "nota_afinidade": 85,
                "categoria_editorial": "ECONOMIA_BOLSO",
                "justificativa_afinidade": "Impacto direto no salário.",
                "nome": "Corte Forte",
                "title": "Salário mínimo tem nova regra aprovada hoje",
                "start": 70.0,
                "end": 135.0,
                "titulo_capa": "NO SEU BOLSO: NOVO PISO!",
                "texto_publicacao": "Texto forte.",
                "hashtags": "#PolíticaDireta #Salário #Economia #Brasil #Notícias",
            },
        ]
        fake_resp = SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))
        fake_model = SimpleNamespace(generate_content=lambda prompt: fake_resp)

        with tempfile.TemporaryDirectory() as tmpdir:
            srt_path = Path(tmpdir) / "20261205_abc12345678_teste.srt"
            srt_path.write_text("1\n00:00:10,000 --> 00:02:20,000\nTexto de teste.\n", encoding="utf-8")
            with patch.object(analisar_srt.genai, "GenerativeModel", return_value=fake_model):
                cortes = analisar_srt.analisar_srt_com_gemini(srt_path)

        self.assertEqual(len(cortes), 2)
        self.assertEqual(cortes[0]["status"], manifesto.STATUS_DESCARTADO)
        self.assertEqual(cortes[1]["status"], manifesto.STATUS_PENDENTE)


if __name__ == "__main__":
    unittest.main()
