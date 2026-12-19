import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import cortes
import limpeza
import manifesto
import pipeline_youtube
import ponte_shorts_longos
import publicar_youtube


@contextlib.contextmanager
def _workspace_isolado():
    """Cria workspace temporário isolado e faz patch dos caminhos globais de módulo."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        temp_dir = base / "temp"
        output_dir = base / "cortes_prontos"
        fila_dir = temp_dir / "fila_edicao"
        editados_dir = temp_dir / "cortes_editados"
        logs_dir = base / "logs"
        temp_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)
        manifesto_file = temp_dir / "tarefas_corte.json"
        manifesto_legado = temp_dir / "tarefas_corte.legacy.json"
        vetados_file = temp_dir / "videos_vetados.json"
        inelegiveis_file = temp_dir / "longos_inelegiveis.json"
        hist_file = base / "historico_srt_analisados.txt"
        demanda_file = temp_dir / "demanda_longos.json"
        playlists_file = temp_dir / "playlists_categorias.json"
        checklist_file = output_dir / "ponte_shorts_longos.md"
        lock_file = temp_dir / ".pipeline_youtube.lock"

        with patch.multiple(
            manifesto,
            BASE_DIR=base,
            TEMP_DIR=temp_dir,
            OUTPUT_DIR=output_dir,
            FILA_EDICAO_DIR=fila_dir,
            CORTES_EDITADOS_DIR=editados_dir,
            MANIFESTO_FILE=manifesto_file,
            MANIFESTO_LEGADO_FILE=manifesto_legado,
            VIDEOS_VETADOS_FILE=vetados_file,
            LONGOS_INELEGIVEIS_FILE=inelegiveis_file,
        ), patch.multiple(
            cortes,
            BASE_DIR=base,
            TEMP_DIR=temp_dir,
            OUTPUT_DIR=output_dir,
            FILA_EDICAO_DIR=fila_dir,
            CORTES_EDITADOS_DIR=editados_dir,
        ), patch.multiple(
            publicar_youtube,
            BASE_DIR=base,
            OUTPUT_DIR=output_dir,
            CLIENT_SECRETS_FILE=base / "client_secrets.json",
            TOKEN_FILE=base / "token.json",
        ), patch.multiple(
            limpeza,
            BASE_DIR=base,
            TEMP_DIR=temp_dir,
            OUTPUT_DIR=output_dir,
            HISTORICO_SRT_FILE=hist_file,
            YOUTUBE_LOCK_FILE=lock_file,
            FILA_EDICAO_DIR=fila_dir,
            CORTES_EDITADOS_DIR=editados_dir,
        ), patch.multiple(
            pipeline_youtube,
            BASE_DIR=base,
            LOGS_DIR=logs_dir,
            LOCK_FILE=lock_file,
        ), patch.multiple(
            ponte_shorts_longos,
            BASE_DIR=base,
            TEMP_DIR=temp_dir,
            OUTPUT_DIR=output_dir,
            DEMANDA_FILE=demanda_file,
            PLAYLISTS_FILE=playlists_file,
            CHECKLIST_FILE=checklist_file,
        ):
            yield {
                "base": base,
                "temp_dir": temp_dir,
                "output_dir": output_dir,
                "fila_dir": fila_dir,
                "editados_dir": editados_dir,
                "logs_dir": logs_dir,
                "manifesto_file": manifesto_file,
                "hist_file": hist_file,
                "lock_file": lock_file,
            }


def _gerar_mp4_sintetico_16x9(destino: Path, duracao: int = 15) -> None:
    """Gera um MP4 1280x720 com vídeo sintético e áudio senoidal silencioso."""
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duracao}:size=1280x720:rate=30",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duracao}",
        "-af",
        "volume=0",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        str(destino),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Falha ao gerar vídeo sintético via ffmpeg: {proc.stderr}")


def _ffprobe_streams(caminho: Path) -> dict:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height",
            "-of",
            "json",
            str(caminho),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


class TestCortesBruto16x9(unittest.TestCase):
    def test_recortar_bruto16x9_real_ffmpeg_e_srt_deslocado(self):
        with _workspace_isolado() as ws:
            video_nome = "20261215_abc12345678_debate_teste.mp4"
            video_path = ws["temp_dir"] / video_nome
            srt_path = ws["temp_dir"] / "20261215_abc12345678_debate_teste.srt"

            _gerar_mp4_sintetico_16x9(video_path, duracao=15)
            srt_path.write_text(
                "\n".join(
                    [
                        "1",
                        "00:00:01,000 --> 00:00:03,000",
                        "Fora antes",
                        "",
                        "2",
                        "00:00:04,500 --> 00:00:06,200",
                        "Atravessa inicio",
                        "",
                        "3",
                        "00:00:07,000 --> 00:00:09,500",
                        "Dentro do corte",
                        "",
                        "4",
                        "00:00:11,000 --> 00:00:14,000",
                        "Fora depois",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            tid = "abc12345678_1"
            tarefa = {
                "id": tid,
                "ordem": 1,
                "horario_sugerido": "11:30",
                "nome": "debate_teste",
                "video_path": video_nome,
                "title": "Debate Teste",
                "start": 5.0,
                "end": 10.0,
                "status": manifesto.STATUS_PENDENTE,
                "criado_em": manifesto.agora_iso(),
                "arquivo_final": None,
                "modo": None,
            }
            manifesto_completo = [tarefa]
            manifesto.salvar(manifesto_completo)

            resultados = cortes.recortar_videos_locais(
                cortes.MODO_BRUTO_16X9,
                [tarefa],
                manifesto_completo,
            )

            self.assertEqual(len(resultados), 1)
            self.assertIsNotNone(resultados[0][1])
            self.assertIsNone(resultados[0][2])

            raw_mp4 = ws["fila_dir"] / f"{tid}_raw16x9.mp4"
            raw_srt = ws["fila_dir"] / f"{tid}.srt"
            self.assertTrue(raw_mp4.exists())
            self.assertGreater(raw_mp4.stat().st_size, 0)
            self.assertLessEqual(raw_mp4.stat().st_size, cortes.BRUTO_16X9_LIMITE_BYTES)
            self.assertFalse(raw_mp4.with_suffix(".tmp.mp4").exists())

            probe = _ffprobe_streams(raw_mp4)
            streams = probe.get("streams", [])
            tipos = {s.get("codec_type") for s in streams}
            self.assertIn("video", tipos)
            self.assertIn("audio", tipos)
            video_stream = next(s for s in streams if s.get("codec_type") == "video")
            self.assertEqual(int(video_stream["width"]), 1280)
            self.assertEqual(int(video_stream["height"]), 720)

            self.assertTrue(raw_srt.exists())
            srt_txt = raw_srt.read_text(encoding="utf-8")
            self.assertNotIn("Fora antes", srt_txt)
            self.assertNotIn("Fora depois", srt_txt)
            self.assertIn("Atravessa inicio", srt_txt)
            self.assertIn("Dentro do corte", srt_txt)

            blocos = [b.strip().splitlines() for b in srt_txt.strip().split("\n\n")]
            self.assertEqual(len(blocos), 2)
            self.assertEqual(blocos[0][0], "1")
            self.assertEqual(blocos[0][1], "00:00:00,000 --> 00:00:01,200")
            self.assertEqual(blocos[1][0], "2")
            self.assertEqual(blocos[1][1], "00:00:02,000 --> 00:00:04,500")

            self.assertEqual(
                tarefa["arquivo_bruto_16x9"],
                f"temp/fila_edicao/{tid}_raw16x9.mp4",
            )
            self.assertEqual(tarefa["srt_corte"], f"temp/fila_edicao/{tid}.srt")
            self.assertEqual(tarefa["modo"], "bruto16x9")
            self.assertEqual(tarefa["status"], manifesto.STATUS_AGUARDANDO_EDICAO)

            disco = manifesto.carregar()
            self.assertEqual(disco[0]["status"], manifesto.STATUS_AGUARDANDO_EDICAO)
            self.assertEqual(
                disco[0]["arquivo_bruto_16x9"],
                f"temp/fila_edicao/{tid}_raw16x9.mp4",
            )

    def test_calcular_bitrate_video_bruto_16x9_por_duracao(self):
        self.assertEqual(cortes.calcular_bitrate_video_bruto_16x9(40), 1100)
        self.assertEqual(cortes.calcular_bitrate_video_bruto_16x9(75), 818)
        self.assertEqual(cortes.calcular_bitrate_video_bruto_16x9(90), 663)
        self.assertEqual(cortes.calcular_bitrate_video_bruto_16x9(140), 387)
        self.assertEqual(cortes.calcular_bitrate_video_bruto_16x9(0.5), 1100)
        self.assertEqual(cortes.calcular_bitrate_video_bruto_16x9(200), 350)

    def test_extrair_bruto_16x9_comando_720p_e_replace_atomico_com_retry(self):
        with _workspace_isolado() as ws:
            origem = ws["temp_dir"] / "origem.mp4"
            origem.write_bytes(b"fake_input")
            saida = ws["fila_dir"] / "x1_raw16x9.mp4"
            tmp_esperado = saida.with_suffix(".tmp.mp4")

            comandos_executados: list[list[str]] = []

            def fake_run(cmd, **kwargs):
                comandos_executados.append(list(cmd))
                if cmd[0] == "ffmpeg":
                    destino = Path(cmd[-1])
                    destino.parent.mkdir(parents=True, exist_ok=True)
                    destino.write_bytes(b"mp4_ok_720p" * 100)
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                if cmd[0] == "ffprobe":
                    payload = json.dumps(
                        {"streams": [{"codec_type": "video", "width": 1280, "height": 720}]}
                    )
                    return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr="")
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="erro")

            real_replace = os.replace
            chamadas_replace = {"n": 0}

            def replace_instavel(src, dst):
                chamadas_replace["n"] += 1
                if chamadas_replace["n"] <= 2:
                    raise PermissionError(13, "Acesso negado")
                return real_replace(src, dst)

            with patch.object(cortes.subprocess, "run", side_effect=fake_run), patch.object(
                cortes.os, "replace", side_effect=replace_instavel
            ) as mock_replace, patch.object(cortes.time, "sleep") as mock_sleep:
                ok = cortes.extrair_bruto_16x9(origem, 5.0, 75.0, saida)

            self.assertTrue(ok)
            ffmpeg_cmds = [c for c in comandos_executados if c[0] == "ffmpeg"]
            self.assertEqual(len(ffmpeg_cmds), 1)
            cmd = ffmpeg_cmds[0]
            self.assertNotIn("copy", cmd)
            self.assertIn("scale=-2:'min(720,ih)'", cmd)
            self.assertIn("libx264", cmd)
            self.assertIn("fast", cmd)
            self.assertIn("-crf", cmd)
            self.assertEqual(cmd[cmd.index("-crf") + 1], "24")
            self.assertEqual(cmd[cmd.index("-maxrate") + 1], "818k")
            self.assertEqual(cmd[cmd.index("-bufsize") + 1], "1636k")
            self.assertEqual(cmd[cmd.index("-pix_fmt") + 1], "yuv420p")
            self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
            self.assertEqual(cmd[cmd.index("-b:a") + 1], "96k")
            self.assertEqual(cmd[cmd.index("-ar") + 1], "48000")
            self.assertEqual(cmd[cmd.index("-movflags") + 1], "+faststart")
            self.assertEqual(Path(cmd[-1]), tmp_esperado)
            self.assertEqual(mock_replace.call_count, 3)
            self.assertEqual([round(c.args[0], 4) for c in mock_sleep.call_args_list], [0.2, 0.4])
            self.assertTrue(saida.exists())
            self.assertFalse(tmp_esperado.exists())

    def test_extrair_bruto_16x9_fallback_quando_excede_9_5_mb(self):
        with _workspace_isolado() as ws:
            origem = ws["temp_dir"] / "origem.mp4"
            origem.write_bytes(b"fake_input")
            saida = ws["fila_dir"] / "fb_raw16x9.mp4"
            tmp_esperado = saida.with_suffix(".tmp.mp4")

            comandos_ffmpeg: list[list[str]] = []
            tamanho_pass1 = 11 * 1024 * 1024
            tamanho_pass2 = 8 * 1024 * 1024

            def fake_run(cmd, **kwargs):
                if cmd[0] == "ffmpeg":
                    comandos_ffmpeg.append(list(cmd))
                    destino = Path(cmd[-1])
                    destino.parent.mkdir(parents=True, exist_ok=True)
                    tamanho = tamanho_pass1 if len(comandos_ffmpeg) == 1 else tamanho_pass2
                    destino.write_bytes(b"\0" * tamanho)
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                if cmd[0] == "ffprobe":
                    payload = json.dumps(
                        {"streams": [{"codec_type": "video", "width": 1280, "height": 720}]}
                    )
                    return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr="")
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="erro")

            with patch.object(cortes.subprocess, "run", side_effect=fake_run):
                ok = cortes.extrair_bruto_16x9(origem, 0.0, 75.0, saida)

            self.assertTrue(ok)
            self.assertEqual(len(comandos_ffmpeg), 2)
            cmd1, cmd2 = comandos_ffmpeg
            self.assertIn("-crf", cmd1)
            self.assertEqual(cmd1[cmd1.index("-maxrate") + 1], "818k")
            self.assertNotIn("-crf", cmd2)
            self.assertIn("-b:v", cmd2)
            v_fb = int(cmd2[cmd2.index("-b:v") + 1].rstrip("k"))
            self.assertLess(v_fb, 818)
            self.assertEqual(cmd2[cmd2.index("-maxrate") + 1], f"{v_fb}k")
            self.assertEqual(cmd2[cmd2.index("-bufsize") + 1], f"{2 * v_fb}k")
            self.assertEqual(saida.stat().st_size, tamanho_pass2)
            self.assertFalse(tmp_esperado.exists())

    def test_extrair_bruto_16x9_falha_quando_fallback_tambem_excede_9_5_mb(self):
        with _workspace_isolado() as ws:
            origem = ws["temp_dir"] / "origem.mp4"
            origem.write_bytes(b"fake_input")
            saida = ws["fila_dir"] / "fb_fail_raw16x9.mp4"
            tmp_esperado = saida.with_suffix(".tmp.mp4")

            tamanho_grande = 10 * 1024 * 1024

            def fake_run(cmd, **kwargs):
                if cmd[0] == "ffmpeg":
                    destino = Path(cmd[-1])
                    destino.parent.mkdir(parents=True, exist_ok=True)
                    destino.write_bytes(b"\0" * tamanho_grande)
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                if cmd[0] == "ffprobe":
                    payload = json.dumps(
                        {"streams": [{"codec_type": "video", "width": 1280, "height": 720}]}
                    )
                    return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr="")
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="erro")

            with patch.object(cortes.subprocess, "run", side_effect=fake_run):
                ok = cortes.extrair_bruto_16x9(origem, 0.0, 75.0, saida)

            self.assertFalse(ok)
            self.assertFalse(tmp_esperado.exists())
            self.assertFalse(saida.exists())

    def test_main_bruto16x9_cria_pastas_mesmo_com_zero_pendentes(self):
        with _workspace_isolado() as ws:
            manifesto.salvar(
                [
                    {
                        "id": "abc12345678_1",
                        "nome": "ja_publicado",
                        "video_path": "20261215_abc12345678_v.mp4",
                        "title": "Publicado",
                        "start": 0.0,
                        "end": 10.0,
                        "status": manifesto.STATUS_PUBLICADO,
                    }
                ]
            )
            self.assertFalse(ws["fila_dir"].exists())
            self.assertFalse(ws["editados_dir"].exists())

            with patch.object(sys, "argv", ["cortes.py", "--modo", "bruto16x9"]):
                with self.assertRaises(SystemExit) as cm:
                    cortes.main()

            self.assertEqual(cm.exception.code, 0)
            self.assertTrue(ws["fila_dir"].is_dir())
            self.assertTrue(ws["editados_dir"].is_dir())


class TestPublicarYoutubeSomenteEditados(unittest.TestCase):
    def test_cenario_a_short_aguardando_edicao_nao_publica_nem_expira(self):
        with _workspace_isolado():
            tarefa = {
                "id": "shortA_1",
                "ordem": 1,
                "horario_sugerido": "11:30",
                "nome": "short_a",
                "video_path": "20261215_shortAAAAAA_v.mp4",
                "title": "Short A recente",
                "start": 1.0,
                "end": 30.0,
                "status": manifesto.STATUS_AGUARDANDO_EDICAO,
                "criado_em": datetime.now().isoformat(timespec="seconds"),
                "arquivo_bruto_16x9": "temp/fila_edicao/shortA_1_raw16x9.mp4",
                "nota_afinidade": 95,
            }
            manifesto.salvar([tarefa])

            with patch.object(
                sys,
                "argv",
                ["publicar_youtube.py", "--todos", "--somente-editados", "--simular"],
            ), patch.object(publicar_youtube, "obter_servico_youtube") as mock_auth, patch.object(
                publicar_youtube, "fazer_upload_corte"
            ) as mock_upload:
                with self.assertRaises(SystemExit) as cm:
                    publicar_youtube.main()

            self.assertEqual(cm.exception.code, 0)
            mock_auth.assert_not_called()
            mock_upload.assert_not_called()
            disco = manifesto.carregar()
            self.assertEqual(disco[0]["status"], manifesto.STATUS_AGUARDANDO_EDICAO)

    def test_cenario_b_short_editado_reelv3_sincroniza_seleciona_e_nao_anexa_selo(self):
        with _workspace_isolado() as ws:
            tid = "shortB_1"
            ws["editados_dir"].mkdir(parents=True, exist_ok=True)
            arq_editado = ws["editados_dir"] / f"{tid}_reelv3.mp4"
            arq_editado.write_bytes(b"mp4_reelv3_masterizado" * 10)

            tarefa = {
                "id": tid,
                "ordem": 1,
                "horario_sugerido": "11:30",
                "nome": "short_b",
                "video_path": "20261215_shortBBBBBB_v.mp4",
                "title": "Short B Editado",
                "texto_publicacao": "Texto do short B",
                "hashtags": "#PoliticaDireta #Brasil",
                "start": 1.0,
                "end": 35.0,
                "status": manifesto.STATUS_AGUARDANDO_EDICAO,
                "criado_em": datetime.now().isoformat(timespec="seconds"),
                "nota_afinidade": 95,
            }
            manifesto.salvar([tarefa])

            # 1) Testa sincronizar_cortes_editados diretamente (persistência no manifesto)
            sincronizados = publicar_youtube.sincronizar_cortes_editados(
                [dict(tarefa)],
                base_dir=ws["base"],
                editados_dir=ws["editados_dir"],
                simular=False,
            )
            self.assertEqual(len(sincronizados), 1)
            self.assertEqual(
                sincronizados[0]["arquivo_final"],
                f"temp/cortes_editados/{tid}_reelv3.mp4",
            )
            self.assertTrue(sincronizados[0]["editado_reelv3"])
            self.assertEqual(sincronizados[0]["status"], manifesto.STATUS_EDITADO_PRONTO)

            disco = manifesto.carregar()
            self.assertEqual(disco[0]["status"], manifesto.STATUS_EDITADO_PRONTO)
            self.assertTrue(disco[0]["editado_reelv3"])

            # 2) Testa main() com --todos --somente-editados --simular (voltando para aguardando_edicao para validar sync + seleção)
            tarefa["status"] = manifesto.STATUS_AGUARDANDO_EDICAO
            tarefa.pop("editado_reelv3", None)
            tarefa["arquivo_final"] = None
            manifesto.salvar([tarefa])

            buf = io.StringIO()
            with patch.object(
                sys,
                "argv",
                ["publicar_youtube.py", "--todos", "--somente-editados", "--simular"],
            ), contextlib.redirect_stdout(buf):
                with self.assertRaises(SystemExit) as cm:
                    publicar_youtube.main()

            self.assertEqual(cm.exception.code, 0)
            saida = buf.getvalue()
            self.assertIn(tid, saida)
            self.assertIn("[DIRETO reelv3 - sem selo]", saida)

            # 3) Testa fazer_upload_corte: não chama _anexar_selo_youtube_short por padrão
            tarefa_pronta = sincronizados[0]
            fake_req = MagicMock()
            fake_req.next_chunk.return_value = (None, {"id": "yt_vid_123"})
            fake_youtube = MagicMock()
            fake_youtube.videos.return_value.insert.return_value = fake_req

            with patch.object(
                publicar_youtube, "_anexar_selo_youtube_short"
            ) as mock_selo, patch.object(
                publicar_youtube, "MediaFileUpload", return_value=MagicMock()
            ):
                vid_id = publicar_youtube.fazer_upload_corte(
                    fake_youtube,
                    tarefa_pronta,
                    agendar=False,
                    privado=True,
                    forcar_selo_editados=False,
                )
            self.assertEqual(vid_id, "yt_vid_123")
            mock_selo.assert_not_called()

            # E com forcar_selo_editados=True, deve chamar _anexar_selo_youtube_short
            with patch.object(
                publicar_youtube,
                "_anexar_selo_youtube_short",
                return_value=(arq_editado, False),
            ) as mock_selo_forcar, patch.object(
                publicar_youtube, "MediaFileUpload", return_value=MagicMock()
            ):
                vid_id_forcar = publicar_youtube.fazer_upload_corte(
                    fake_youtube,
                    tarefa_pronta,
                    agendar=False,
                    privado=True,
                    forcar_selo_editados=True,
                )
            self.assertEqual(vid_id_forcar, "yt_vid_123")
            mock_selo_forcar.assert_called_once()

    def test_cenario_c_longo_16x9_renderizado_nao_e_bloqueado_por_somente_editados(self):
        with _workspace_isolado() as ws:
            longo_mp4 = ws["output_dir"] / "corte_longo_1_analise.mp4"
            longo_mp4.write_bytes(b"mp4_longo_16x9" * 10)
            tarefa_longo = {
                "id": "longo_1",
                "tipo": "longo",
                "ordem": 1,
                "horario_sugerido": "18:00",
                "nome": "analise",
                "video_path": "20261215_longo123456_v.mp4",
                "title": "Análise Completa 16:9",
                "texto_publicacao": "Resumo do longo",
                "hashtags": "#PoliticaDireta",
                "status": manifesto.STATUS_RENDERIZADO,
                "arquivo_final": f"cortes_prontos/{longo_mp4.name}",
                "criado_em": datetime.now().isoformat(timespec="seconds"),
                "nota_afinidade": 92,
            }
            manifesto.salvar([tarefa_longo])

            buf = io.StringIO()
            with patch.object(
                sys,
                "argv",
                ["publicar_youtube.py", "--todos", "--somente-editados", "--simular"],
            ), contextlib.redirect_stdout(buf):
                with self.assertRaises(SystemExit) as cm:
                    publicar_youtube.main()

            self.assertEqual(cm.exception.code, 0)
            saida = buf.getvalue()
            self.assertIn("longo_1", saida)
            self.assertIn("[LONGO 16:9]", saida)

    def test_cenario_d_short_aguardando_edicao_expira_apos_5_dias_quando_nao_simular(self):
        with _workspace_isolado():
            criado_antigo = (datetime.now() - timedelta(days=6)).isoformat(timespec="seconds")
            tarefa = {
                "id": "shortD_1",
                "ordem": 1,
                "horario_sugerido": "11:30",
                "nome": "short_velho",
                "video_path": "20261209_shortDDDDDD_v.mp4",
                "title": "Short Expirado",
                "start": 1.0,
                "end": 25.0,
                "status": manifesto.STATUS_AGUARDANDO_EDICAO,
                "criado_em": criado_antigo,
                "nota_afinidade": 95,
            }
            manifesto.salvar([tarefa])

            with patch.object(
                sys,
                "argv",
                ["publicar_youtube.py", "--todos", "--somente-editados"],
            ), patch.object(publicar_youtube, "obter_servico_youtube") as mock_auth:
                with self.assertRaises(SystemExit) as cm:
                    publicar_youtube.main()

            self.assertEqual(cm.exception.code, 0)
            mock_auth.assert_not_called()
            disco = manifesto.carregar()
            self.assertEqual(disco[0]["status"], manifesto.STATUS_EXPIRADO)


class TestLimpezaReelV3(unittest.TestCase):
    def test_limpar_fila_edicao_preserva_ativos_e_remove_finalizados(self):
        with _workspace_isolado() as ws:
            ws["fila_dir"].mkdir(parents=True, exist_ok=True)
            protegidos = [
                manifesto.STATUS_PENDENTE,
                manifesto.STATUS_AGUARDANDO_EDICAO,
                manifesto.STATUS_EDITADO_PRONTO,
                manifesto.STATUS_RENDERIZADO,
            ]
            limpaveis = [
                manifesto.STATUS_PUBLICADO,
                manifesto.STATUS_EXPIRADO,
            ]
            tarefas = []
            for idx, st in enumerate(protegidos + limpaveis, start=1):
                tid = f"t{idx}_1"
                mp4 = ws["fila_dir"] / f"{tid}_raw16x9.mp4"
                srt = ws["fila_dir"] / f"{tid}.srt"
                mp4.write_bytes(b"raw" * 10)
                srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nOi\n", encoding="utf-8")
                tarefas.append(
                    {
                        "id": tid,
                        "status": st,
                        "arquivo_bruto_16x9": f"temp/fila_edicao/{tid}_raw16x9.mp4",
                        "srt_corte": f"temp/fila_edicao/{tid}.srt",
                    }
                )

            res = limpeza.limpar_fila_edicao(
                tarefas,
                fila_edicao_dir=ws["fila_dir"],
                base_dir=ws["base"],
                simular=False,
            )

            self.assertEqual(res["removidos"], 4)
            for idx, st in enumerate(protegidos + limpaveis, start=1):
                tid = f"t{idx}_1"
                mp4 = ws["fila_dir"] / f"{tid}_raw16x9.mp4"
                srt = ws["fila_dir"] / f"{tid}.srt"
                if st in protegidos:
                    self.assertTrue(mp4.exists(), f"Deveria preservar {mp4.name} ({st})")
                    self.assertTrue(srt.exists(), f"Deveria preservar {srt.name} ({st})")
                else:
                    self.assertFalse(mp4.exists(), f"Deveria remover {mp4.name} ({st})")
                    self.assertFalse(srt.exists(), f"Deveria remover {srt.name} ({st})")

    def test_limpar_cortes_editados_preserva_e_remove_conforme_status_e_kwai(self):
        with _workspace_isolado() as ws:
            ws["editados_dir"].mkdir(parents=True, exist_ok=True)
            agora = datetime.now()
            recente_iso = (agora - timedelta(days=2)).isoformat(timespec="seconds")

            def _mk_editado(tid: str) -> Path:
                p = ws["editados_dir"] / f"{tid}_reelv3.mp4"
                p.write_bytes(b"editado_reelv3" * 10)
                return p

            p_ed = _mk_editado("e_pronto")
            p_ag = _mk_editado("e_aguard")
            p_pub_sem_kwai = _mk_editado("e_pub_sem_kwai")
            p_pub_com_kwai = _mk_editado("e_pub_com_kwai")
            p_exp = _mk_editado("e_expirado")

            tarefas = [
                {
                    "id": "e_pronto",
                    "status": manifesto.STATUS_EDITADO_PRONTO,
                    "arquivo_final": "temp/cortes_editados/e_pronto_reelv3.mp4",
                },
                {
                    "id": "e_aguard",
                    "status": manifesto.STATUS_AGUARDANDO_EDICAO,
                    "arquivo_final": "temp/cortes_editados/e_aguard_reelv3.mp4",
                },
                {
                    "id": "e_pub_sem_kwai",
                    "status": manifesto.STATUS_PUBLICADO,
                    "publicado_kwai": False,
                    "publicado_em": recente_iso,
                    "arquivo_final": "temp/cortes_editados/e_pub_sem_kwai_reelv3.mp4",
                },
                {
                    "id": "e_pub_com_kwai",
                    "status": manifesto.STATUS_PUBLICADO,
                    "publicado_kwai": True,
                    "publicado_em": recente_iso,
                    "arquivo_final": "temp/cortes_editados/e_pub_com_kwai_reelv3.mp4",
                },
                {
                    "id": "e_expirado",
                    "status": manifesto.STATUS_EXPIRADO,
                    "arquivo_final": "temp/cortes_editados/e_expirado_reelv3.mp4",
                },
            ]
            manifesto.salvar(tarefas)

            res = limpeza.limpar_cortes_prontos(
                tarefas,
                output_dir=ws["output_dir"],
                base_dir=ws["base"],
                simular=False,
                agora=agora,
            )

            self.assertEqual(res["removidos"], 2)
            self.assertTrue(p_ed.exists())
            self.assertTrue(p_ag.exists())
            self.assertTrue(p_pub_sem_kwai.exists())
            self.assertFalse(p_pub_com_kwai.exists())
            self.assertFalse(p_exp.exists())

    def test_video_original_elegivel_para_bruto16x9_valido_vs_ausente_ou_vazio(self):
        with _workspace_isolado() as ws:
            ws["fila_dir"].mkdir(parents=True, exist_ok=True)
            v_ok = ws["temp_dir"] / "20261215_vidOK123456_ok.mp4"
            v_miss = ws["temp_dir"] / "20261215_vidMS123456_miss.mp4"
            v_zero = ws["temp_dir"] / "20261215_vidZR123456_zero.mp4"
            for v in (v_ok, v_miss, v_zero):
                v.write_bytes(b"original_grande" * 100)

            (ws["fila_dir"] / "ok_1_raw16x9.mp4").write_bytes(b"bruto_valido")
            (ws["fila_dir"] / "zero_1_raw16x9.mp4").write_bytes(b"")

            analisados = {
                v_ok.with_suffix(".srt").name,
                v_miss.with_suffix(".srt").name,
                v_zero.with_suffix(".srt").name,
            }
            tarefas = [
                {
                    "id": "ok_1",
                    "video_path": v_ok.name,
                    "status": manifesto.STATUS_AGUARDANDO_EDICAO,
                    "arquivo_bruto_16x9": "temp/fila_edicao/ok_1_raw16x9.mp4",
                },
                {
                    "id": "miss_1",
                    "video_path": v_miss.name,
                    "status": manifesto.STATUS_AGUARDANDO_EDICAO,
                    "arquivo_bruto_16x9": "temp/fila_edicao/miss_1_raw16x9.mp4",
                },
                {
                    "id": "zero_1",
                    "video_path": v_zero.name,
                    "status": manifesto.STATUS_AGUARDANDO_EDICAO,
                    "arquivo_bruto_16x9": "temp/fila_edicao/zero_1_raw16x9.mp4",
                },
            ]

            self.assertEqual(
                limpeza.video_original_elegivel(
                    v_ok, tarefas, analisados, base_dir=ws["base"], output_dir=ws["output_dir"]
                ),
                (True, "processado"),
            )
            self.assertEqual(
                limpeza.video_original_elegivel(
                    v_miss, tarefas, analisados, base_dir=ws["base"], output_dir=ws["output_dir"]
                ),
                (False, "corte_bruto_16x9_invalido"),
            )
            self.assertEqual(
                limpeza.video_original_elegivel(
                    v_zero, tarefas, analisados, base_dir=ws["base"], output_dir=ws["output_dir"]
                ),
                (False, "corte_bruto_16x9_invalido"),
            )


class TestPipelineYoutubeFases(unittest.TestCase):
    def test_fase_coleta_sem_metricas_executa_etapas_corretas(self):
        with _workspace_isolado():
            etapas: list[tuple[str, list[str]]] = []

            def fake_executar(nome, cmd, log_file, obrigatoria=False):
                etapas.append((nome, list(cmd)))
                return True

            with patch.object(
                pipeline_youtube, "_executar_etapa", side_effect=fake_executar
            ), patch.object(
                sys,
                "argv",
                ["pipeline_youtube.py", "--fase", "coleta", "--sem-metricas"],
            ):
                pipeline_youtube.main()

            scripts_cmds = [cmd[1:] for _, cmd in etapas]
            self.assertEqual(
                scripts_cmds,
                [
                    ["ponte_shorts_longos.py", "--radar"],
                    ["download.py", "--monitor"],
                    ["gerador_srt.py", "small"],
                    ["analisar_srt.py", "--novos", "--max-cortes", "2"],
                    ["cortes.py", "--modo", "bruto16x9"],
                    ["curadoria_longos.py", "--limite", "1"],
                    ["limpeza.py", "--ignorar-lock"],
                ],
            )
            todos_nomes = " | ".join(nome for nome, _ in etapas)
            self.assertNotIn("avaliar_metricas.py", str(scripts_cmds))
            self.assertNotIn("publicar_youtube.py", str(scripts_cmds))
            self.assertNotIn("--aplicar", str(scripts_cmds))
            self.assertNotIn("6/7", todos_nomes)
            self.assertNotIn("6.5/7", todos_nomes)

    def test_fase_publicar_executa_etapas_corretas(self):
        with _workspace_isolado():
            etapas: list[tuple[str, list[str]]] = []

            def fake_executar(nome, cmd, log_file, obrigatoria=False):
                etapas.append((nome, list(cmd)))
                return True

            with patch.object(
                pipeline_youtube, "_executar_etapa", side_effect=fake_executar
            ), patch.object(
                sys,
                "argv",
                ["pipeline_youtube.py", "--fase", "publicar"],
            ):
                pipeline_youtube.main()

            scripts_cmds = [cmd[1:] for _, cmd in etapas]
            self.assertEqual(
                scripts_cmds,
                [
                    [
                        "publicar_youtube.py",
                        "--todos",
                        "--por-dia",
                        "6",
                        "--limite",
                        "3",
                        "--somente-editados",
                    ],
                    ["ponte_shorts_longos.py", "--aplicar", "--max-ops", "3"],
                    ["limpeza.py", "--ignorar-lock"],
                ],
            )
            scripts_executados = [c[0] for c in scripts_cmds]
            for proibido in (
                "avaliar_metricas.py",
                "download.py",
                "gerador_srt.py",
                "analisar_srt.py",
                "cortes.py",
                "curadoria_longos.py",
            ):
                self.assertNotIn(proibido, scripts_executados)
            self.assertNotIn(["ponte_shorts_longos.py", "--radar"], scripts_cmds)


class TestPonteShortsLongosResgatarFonte(unittest.TestCase):
    def test_resgatar_fonte_passa_cookies_js_runtimes_headers_e_formato_sem_ext_mp4(self):
        with _workspace_isolado() as ws:
            video_nome = "20261215_abc12345678_debate.mp4"
            srt_path = ws["temp_dir"] / "20261215_abc12345678_debate.srt"
            srt_path.write_text("1\n00:00:00,000 --> 00:00:02,000\nTexto\n", encoding="utf-8")
            cookies_path = ws["base"] / "cookies.txt"
            cookies_path.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

            opcoes_capturadas: dict = {}

            class FakeYoutubeDL:
                def __init__(self, opts):
                    opcoes_capturadas.update(opts)

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc_val, exc_tb):
                    return False

                def extract_info(self, url, download=False):
                    return {"duration": 900}

                def download(self, urls):
                    (ws["temp_dir"] / video_nome).write_bytes(b"resgatado")

            with patch.object(ponte_shorts_longos.yt_dlp, "YoutubeDL", FakeYoutubeDL):
                destino = ponte_shorts_longos.resgatar_fonte(video_nome, simular=False)

            self.assertEqual(destino, ws["temp_dir"] / video_nome)
            self.assertEqual(opcoes_capturadas.get("cookiefile"), str(cookies_path))
            self.assertIn("deno", opcoes_capturadas.get("js_runtimes", {}))
            self.assertIn("node", opcoes_capturadas.get("js_runtimes", {}))
            self.assertIn("Accept-Language", opcoes_capturadas.get("http_headers", {}))
            self.assertIn("youtube", opcoes_capturadas.get("extractor_args", {}))
            self.assertNotIn("[ext=mp4]", opcoes_capturadas.get("format", ""))


if __name__ == "__main__":
    unittest.main()
