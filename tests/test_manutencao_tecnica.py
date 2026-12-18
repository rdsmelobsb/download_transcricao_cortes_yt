import os
import sys
import tempfile
import unittest
from datetime import datetime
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

    def test_pipeline_youtube_lock_timeout_e_agendamento_4h(self):
        self.assertEqual(pipeline_youtube.LOCK_TIMEOUT_SEGUNDOS, 4 * 3600)

        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / ".pipeline_youtube.lock"
            lock_path.write_text("12345 | 2026-12-15T08:00:00", encoding="utf-8")
            agora = datetime.now().timestamp()

            with patch.object(pipeline_youtube, "LOCK_FILE", lock_path):
                os.utime(lock_path, (agora - 3.5 * 3600, agora - 3.5 * 3600))
                self.assertFalse(pipeline_youtube._adquirir_lock())

                os.utime(lock_path, (agora - (4 * 3600 + 60), agora - (4 * 3600 + 60)))
                self.assertTrue(pipeline_youtube._adquirir_lock())

        ps1_path = Path(pipeline_youtube.BASE_DIR) / "agendar_pipelines_windows.ps1"
        ps1_txt = ps1_path.read_text(encoding="utf-8")

        self.assertRegex(
            ps1_txt,
            r'\$SettingsYouTube\s*=\s*New-ScheduledTaskSettingsSet[^\r\n]*(?:\r?\n[^\r\n]+)*?-ExecutionTimeLimit\s*\(New-TimeSpan\s+-Hours\s+4\)',
        )
        self.assertRegex(
            ps1_txt,
            r'\$SettingsKwai\s*=\s*New-ScheduledTaskSettingsSet[^\r\n]*(?:\r?\n[^\r\n]+)*?-ExecutionTimeLimit\s*\(New-TimeSpan\s+-Hours\s+2\)',
        )

        for nome_tarefa_yt in (
            "PoliticaDireta_Pipeline_YouTube_Coleta",
            "PoliticaDireta_Pipeline_YouTube_Publicar",
        ):
            self.assertRegex(
                ps1_txt,
                rf'(?s)Register-ScheduledTask\s+`?\s*-TaskName\s+"{nome_tarefa_yt}".*?-Settings\s+\$SettingsYouTube\b',
            )
        self.assertRegex(
            ps1_txt,
            r'(?s)Register-ScheduledTask\s+`?\s*-TaskName\s+"PoliticaDireta_Pipeline_Kwai".*?-Settings\s+\$SettingsKwai\b',
        )

    def test_agendar_pipelines_windows_suporta_modo_recuperacao_e_normal(self):
        ps1_path = Path(pipeline_youtube.BASE_DIR) / "agendar_pipelines_windows.ps1"
        ps1_txt = ps1_path.read_text(encoding="utf-8")

        self.assertRegex(ps1_txt, r'(?s)param\s*\(.*?\[ValidateSet\("recuperacao",\s*"normal"\)\].*?\[string\]\$Modo\s*=\s*"recuperacao"')
        self.assertIn("pipeline_youtube.py --fase publicar --por-dia 2 --limite 1 --sem-longos", ps1_txt)
        self.assertIn('"pipeline_youtube.py --fase publicar"', ps1_txt)
        self.assertIn('"pipeline_youtube.py --fase coleta"', ps1_txt)
        self.assertIn('"pipeline_kwai.py"', ps1_txt)

        comandos = []
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(pipeline_youtube, "LOGS_DIR", Path(tmp) / "logs"),
            patch.object(pipeline_youtube, "LOCK_FILE", Path(tmp) / ".yt.lock"),
            patch.object(
                pipeline_youtube,
                "_executar_etapa",
                side_effect=lambda n, c, l, obrigatoria=False: comandos.append(list(c)) or True,
            ),
            patch.object(
                sys,
                "argv",
                [
                    "pipeline_youtube.py",
                    "--fase",
                    "publicar",
                    "--por-dia",
                    "2",
                    "--limite",
                    "1",
                    "--sem-longos",
                ],
            ),
        ):
            pipeline_youtube.main()

        cmds_pub = [c for c in comandos if "publicar_youtube.py" in c]
        self.assertEqual(len(cmds_pub), 1)
        self.assertEqual(
            cmds_pub[0][1:],
            [
                "publicar_youtube.py",
                "--todos",
                "--por-dia",
                "2",
                "--limite",
                "1",
                "--somente-editados",
                "--sem-longos",
            ],
        )


if __name__ == "__main__":
    unittest.main()
