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
            lock_path.write_text(f"{os.getpid()} | 2026-12-15T08:00:00", encoding="utf-8")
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

    def test_agendar_pipelines_windows_suporta_modos_balanceado_recuperacao_e_normal(self):
        ps1_path = Path(pipeline_youtube.BASE_DIR) / "agendar_pipelines_windows.ps1"
        ps1_txt = ps1_path.read_text(encoding="utf-8")

        self.assertRegex(
            ps1_txt,
            r'(?s)param\s*\(.*?\[ValidateSet\("balanceado",\s*"recuperacao",\s*"normal"\)\].*?\[string\]\$Modo\s*=\s*"balanceado"',
        )
        self.assertIn("pipeline_youtube.py --fase publicar --por-dia 3 --limite 3 --max-shorts-dia 2 --max-longos-dia 1", ps1_txt)
        self.assertIn("pipeline_youtube.py --fase publicar --por-dia 2 --limite 1 --sem-longos", ps1_txt)
        self.assertIn('"pipeline_youtube.py --fase publicar"', ps1_txt)
        self.assertIn('"pipeline_youtube.py --fase coleta"', ps1_txt)
        self.assertIn('"pipeline_kwai.py"', ps1_txt)
        self.assertIn('Enable-ScheduledTask -TaskName "PoliticaDireta_Pipeline_YouTube_Publicar"', ps1_txt)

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
                    "3",
                    "--limite",
                    "3",
                    "--max-shorts-dia",
                    "2",
                    "--max-longos-dia",
                    "1",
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
                "3",
                "--limite",
                "3",
                "--somente-editados",
                "--max-shorts-dia",
                "2",
                "--max-longos-dia",
                "1",
            ],
        )

    def test_cota_diaria_balanceada_2_shorts_1_longo_todos_cenarios(self):
        import agendador
        import publicar_youtube

        grade = agendador.obter_grade_horarios(por_dia=3)

        def _short(sid: str, h_sug: str = "11:30"):
            return {"id": sid, "tipo": "short", "horario_sugerido": h_sug, "video_path": f"{sid}.mp4"}

        def _longo(lid: str):
            return {"id": lid, "tipo": "longo", "horario_sugerido": "19:30", "video_path": f"{lid}.mp4"}

        def _pub(tid: str, tipo: str, agendado_brt: str):
            return {"id": tid, "tipo": tipo, "status": "publicado", "agendado_para_brt": agendado_brt}

        agora_1045 = datetime(2026, 12, 21, 10, 45, 0)
        agora_1900 = datetime(2026, 12, 21, 19, 0, 0)

        # Cenário 1: 10:45 com 3 Shorts + 2 Longos -> 2 Shorts + 1 Longo em 11:30, 17:30, 20:30
        cand_1 = [_short("s1"), _short("s2"), _short("s3"), _longo("l1"), _longo("l2")]
        sel_1, meta_1 = publicar_youtube.selecionar_por_cota_diaria(
            cand_1, [], grade, agora_1045, max_shorts_dia=2, max_longos_dia=1, limite=3
        )
        self.assertEqual([x["id"] for x in sel_1], ["s1", "l1", "s2"])
        self.assertEqual(meta_1["slots_livres_dia"], 3)
        plano_1 = agendador.planejar_agenda([], sel_1, por_dia=3, agora=agora_1045, usar_afinidade_horario=False)
        self.assertEqual([dt for _, dt, _ in plano_1], [
            datetime(2026, 12, 21, 11, 30),
            datetime(2026, 12, 21, 17, 30),
            datetime(2026, 12, 21, 20, 30),
        ])

        # Cenário 2: 10:45 com 3 Shorts + 0 Longos -> 2 Shorts em 11:30 e 17:30, deixando 20:30 livre
        cand_2 = [_short("s1"), _short("s2"), _short("s3")]
        sel_2, _ = publicar_youtube.selecionar_por_cota_diaria(
            cand_2, [], grade, agora_1045, max_shorts_dia=2, max_longos_dia=1, limite=3
        )
        self.assertEqual([x["id"] for x in sel_2], ["s1", "s2"])
        plano_2 = agendador.planejar_agenda([], sel_2, por_dia=3, agora=agora_1045, usar_afinidade_horario=False)
        self.assertEqual([dt for _, dt, _ in plano_2], [
            datetime(2026, 12, 21, 11, 30),
            datetime(2026, 12, 21, 17, 30),
        ])

        # Cenário 3: 19:00 após cenário 2 com 1 Longo novo -> 1 Longo em 20:30
        man_3 = [_pub("s1", "short", "2026-12-21 11:30"), _pub("s2", "short", "2026-12-21 17:30")]
        sel_3, _ = publicar_youtube.selecionar_por_cota_diaria(
            [_short("s3"), _longo("l1")], man_3, grade, agora_1900, max_shorts_dia=2, max_longos_dia=1, limite=3
        )
        self.assertEqual([x["id"] for x in sel_3], ["l1"])
        plano_3 = agendador.planejar_agenda(man_3, sel_3, por_dia=3, agora=agora_1900, usar_afinidade_horario=False)
        self.assertEqual([dt for _, dt, _ in plano_3], [datetime(2026, 12, 21, 20, 30)])

        # Cenário 4: 19:00 após cenário 1 (2/2 Shorts e 1/1 Longo) -> 0 itens
        man_4 = [
            _pub("s1", "short", "2026-12-21 11:30"),
            _pub("l1", "longo", "2026-12-21 17:30"),
            _pub("s2", "short", "2026-12-21 20:30"),
        ]
        sel_4, _ = publicar_youtube.selecionar_por_cota_diaria(
            [_short("s3"), _longo("l2")], man_4, grade, agora_1900, max_shorts_dia=2, max_longos_dia=1, limite=3
        )
        self.assertEqual(sel_4, [])

        # Cenário 5: 19:00 com 1 Short no dia, 0 Longos, 1 Short + 1 Longo disponíveis e 1 slot livre (20:30)
        man_5 = [_pub("s1", "short", "2026-12-21 11:30")]
        sel_5, _ = publicar_youtube.selecionar_por_cota_diaria(
            [_short("s2"), _longo("l1")], man_5, grade, agora_1900, max_shorts_dia=2, max_longos_dia=1, limite=3
        )
        self.assertEqual([x["id"] for x in sel_5], ["l1"])
        plano_5 = agendador.planejar_agenda(man_5, sel_5, por_dia=3, agora=agora_1900, usar_afinidade_horario=False)
        self.assertEqual([dt for _, dt, _ in plano_5], [datetime(2026, 12, 21, 20, 30)])

    def test_pausa_upload_youtube_72h_bloqueia_publicacao_mantem_coleta_bruta_e_expira(self):
        from datetime import timedelta

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            lock_path = base / ".yt.lock"
            logs_dir = base / "logs"
            pausa_file = base / "pausa_youtube_upload.json"
            t0 = datetime.now().astimezone()

            with (
                patch.object(pipeline_youtube, "LOGS_DIR", logs_dir),
                patch.object(pipeline_youtube, "LOCK_FILE", lock_path),
            ):
                dados = pipeline_youtube.ativar_pausa_upload(72, agora=t0)
                self.assertTrue(pausa_file.exists())
                self.assertEqual(datetime.fromisoformat(dados["pausado_ate"]), t0 + timedelta(hours=72))

                comandos_pub = []
                with (
                    patch.object(
                        pipeline_youtube,
                        "_executar_etapa",
                        side_effect=lambda n, c, l, obrigatoria=False: comandos_pub.append(list(c)) or True,
                    ),
                    patch.object(sys, "argv", ["pipeline_youtube.py", "--fase", "publicar"]),
                ):
                    pipeline_youtube.main()
                self.assertEqual(comandos_pub, [])

                comandos_coleta = []
                with (
                    patch.object(
                        pipeline_youtube,
                        "_executar_etapa",
                        side_effect=lambda n, c, l, obrigatoria=False: comandos_coleta.append(list(c[1:])) or True,
                    ),
                    patch.object(sys, "argv", ["pipeline_youtube.py", "--fase", "coleta"]),
                ):
                    pipeline_youtube.main()
                self.assertEqual(
                    [c[0] for c in comandos_coleta],
                    ["download.py", "gerador_srt.py", "analisar_srt.py", "cortes.py", "limpeza.py"],
                )
                self.assertEqual(comandos_coleta[3], ["cortes.py", "--modo", "bruto16x9"])

                comandos_completa = []
                with (
                    patch.object(
                        pipeline_youtube,
                        "_executar_etapa",
                        side_effect=lambda n, c, l, obrigatoria=False: comandos_completa.append(list(c[1:])) or True,
                    ),
                    patch.object(sys, "argv", ["pipeline_youtube.py", "--fase", "completa"]),
                ):
                    pipeline_youtube.main()
                self.assertEqual(
                    [c[0] for c in comandos_completa],
                    ["download.py", "gerador_srt.py", "analisar_srt.py", "cortes.py", "limpeza.py"],
                )
                self.assertEqual(comandos_completa[3], ["cortes.py", "--modo", "bruto16x9"])

                # Após 72h, a pausa expira e o arquivo é removido automaticamente
                self.assertIsNone(pipeline_youtube.obter_pausa_upload_ativa(agora=t0 + timedelta(hours=72, minutes=1)))
                self.assertFalse(pausa_file.exists())

                comandos_pos = []
                with (
                    patch.object(
                        pipeline_youtube,
                        "_executar_etapa",
                        side_effect=lambda n, c, l, obrigatoria=False: comandos_pos.append(list(c[1:])) or True,
                    ),
                    patch.object(sys, "argv", ["pipeline_youtube.py", "--fase", "publicar"]),
                ):
                    pipeline_youtube.main()
                self.assertEqual(
                    [c[0] for c in comandos_pos],
                    ["publicar_youtube.py", "ponte_shorts_longos.py", "limpeza.py"],
                )

                # Cancelamento manual
                pipeline_youtube.ativar_pausa_upload(24, agora=t0)
                self.assertTrue(pipeline_youtube.cancelar_pausa_upload())
                self.assertFalse(pipeline_youtube.cancelar_pausa_upload())

    def test_adquirir_lock_substitui_lock_orfao_com_pid_morto(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / ".pipeline_youtube.lock"
            lock_path.write_text("999999 | 2026-12-26T19:00:03", encoding="utf-8")
            with (
                patch.object(pipeline_youtube, "LOCK_FILE", lock_path),
                patch.object(pipeline_youtube, "_processo_ativo", return_value=False),
            ):
                self.assertTrue(pipeline_youtube._adquirir_lock())
                self.assertEqual(pipeline_youtube._ler_pid_lock(lock_path), os.getpid())

    def test_executar_etapa_unbuffered_flush_e_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "teste.log"
            cmd = [
                sys.executable,
                "-c",
                "import time; print('linha-antes-do-timeout'); time.sleep(10)",
            ]
            ok = pipeline_youtube._executar_etapa(
                "Etapa lenta",
                cmd,
                log_file,
                obrigatoria=False,
                timeout_seg=0.6,
            )
            self.assertFalse(ok)
            conteudo = log_file.read_text(encoding="utf-8")
            self.assertIn("linha-antes-do-timeout", conteudo)
            self.assertIn("TIMEOUT", conteudo)

    def test_publicar_youtube_nao_interativo_falha_rapido_sem_abrir_navegador(self):
        import publicar_youtube
        from unittest.mock import MagicMock

        creds_exp = MagicMock()
        creds_exp.valid = False
        creds_exp.expired = True
        creds_exp.refresh_token = "fake_refresh"
        creds_exp.refresh.side_effect = RuntimeError("invalid_grant")

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            secrets = base / "client_secrets.json"
            token = base / "token.json"
            secrets.write_text("{}", encoding="utf-8")
            token.write_text("{}", encoding="utf-8")

            with (
                patch.object(publicar_youtube, "CLIENT_SECRETS_FILE", secrets),
                patch.object(publicar_youtube, "TOKEN_FILE", token),
                patch.dict(os.environ, {"PIPELINE_NAO_INTERATIVO": "1"}, clear=False),
                patch.object(publicar_youtube.Credentials, "from_authorized_user_file", return_value=creds_exp),
                patch.object(publicar_youtube.google_auth_oauthlib.flow.InstalledAppFlow, "from_client_secrets_file") as mock_flow,
            ):
                with self.assertRaises(SystemExit) as ctx:
                    publicar_youtube.obter_servico_youtube()
                self.assertEqual(ctx.exception.code, 1)
                mock_flow.assert_not_called()

    def test_publicar_youtube_http_exclui_308_para_upload_resumable(self):
        import publicar_youtube

        http_client = publicar_youtube._criar_http_youtube()
        self.assertEqual(http_client.timeout, publicar_youtube.YOUTUBE_API_HTTP_TIMEOUT_SEG)
        self.assertNotIn(308, http_client.redirect_codes)


if __name__ == "__main__":
    unittest.main()
