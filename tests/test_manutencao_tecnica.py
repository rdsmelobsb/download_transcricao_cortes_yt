import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import download
import gerador_srt
import pipeline_youtube


class TestManutencaoTecnica(unittest.TestCase):
    def test_whisper_padrao_small_e_large_v3_turbo_suportado(self):
        self.assertEqual(gerador_srt.MODELO_PADRAO, "small")
        self.assertIn("large-v3-turbo", gerador_srt.MODELOS_WHISPER)

        comandos = []
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(pipeline_youtube, "LOGS_DIR", Path(tmp) / "logs"),
            patch.object(pipeline_youtube, "LOCK_FILE", Path(tmp) / ".yt.lock"),
            patch.object(pipeline_youtube, "_executar_etapa", side_effect=lambda n, c, l, obrigatoria=False: comandos.append(c) or True),
            patch.object(sys, "argv", ["pipeline_youtube.py", "--sem-metricas"]),
        ):
            pipeline_youtube.main()

        cmds_srt = [c for c in comandos if "gerador_srt.py" in c]
        self.assertEqual(len(cmds_srt), 1)
        self.assertEqual(cmds_srt[0][-1], "small")

        cmds_analisar = [c for c in comandos if "analisar_srt.py" in c]
        self.assertEqual(len(cmds_analisar), 1)
        self.assertIn("--max-cortes", cmds_analisar[0])
        self.assertIn("2", cmds_analisar[0])

    def test_download_configura_idioma_pt_para_youtube_e_accept_language_pt_br(self):
        opts = download._opcoes_base_ydl("temp/%(id)s.%(ext)s")
        self.assertEqual(opts["extractor_args"]["youtube"]["lang"], ["pt"])
        self.assertEqual(opts["extractor_args"]["youtubetab"]["skip"], ["authcheck"])
        self.assertIn("pt-BR", opts["http_headers"]["Accept-Language"])


if __name__ == "__main__":
    unittest.main()
