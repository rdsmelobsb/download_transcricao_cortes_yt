import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import googleapiclient.errors
import httplib2

import agendador
import manifesto
import pipeline_youtube
import ponte_shorts_longos as psl
import publicar_youtube
import reagendador_youtube


def _http_error(status: int, reason: str, message: str = "API error") -> googleapiclient.errors.HttpError:
    resp = httplib2.Response({"status": str(status)})
    payload = json.dumps(
        {
            "error": {
                "code": status,
                "message": message,
                "errors": [{"reason": reason, "message": message}],
            }
        }
    ).encode("utf-8")
    return googleapiclient.errors.HttpError(resp, payload)


@contextlib.contextmanager
def _workspace_isolado():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        temp_dir = base / "temp"
        output_dir = base / "cortes_prontos"
        fila_dir = temp_dir / "fila_edicao"
        editados_dir = temp_dir / "cortes_editados"
        logs_dir = base / "logs"
        temp_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)
        editados_dir.mkdir(parents=True, exist_ok=True)

        manifesto_file = temp_dir / "tarefas_corte.json"
        manifesto_legado = temp_dir / "tarefas_corte.legacy.json"
        vetados_file = temp_dir / "videos_vetados.json"
        inelegiveis_file = temp_dir / "longos_inelegiveis.json"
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
            publicar_youtube,
            BASE_DIR=base,
            OUTPUT_DIR=output_dir,
            CLIENT_SECRETS_FILE=base / "client_secrets.json",
            TOKEN_FILE=base / "token.json",
        ), patch.multiple(
            pipeline_youtube,
            BASE_DIR=base,
            LOGS_DIR=logs_dir,
            LOCK_FILE=lock_file,
        ), patch.multiple(
            psl,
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
            }


class TestSanitizacaoMetadadosYoutube(unittest.TestCase):
    def test_sanitizar_metadados_youtube_compartilhada_e_limpa_caracteres_proibidos(self):
        self.assertTrue(hasattr(publicar_youtube, "sanitizar_metadados_youtube"))
        self.assertIs(psl.sanitizar_metadados_youtube, publicar_youtube.sanitizar_metadados_youtube)

        titulo_bruto = "Urgente -> <Senado>\x00 vota\n\nhoje > tudo! 👨‍👩‍👧‍👦 🇧🇷"
        desc_bruta = (
            "Resumo -> ponto 1 --> ponto 2 => fim\n"
            "\tVoltar <-- <- <script>alert(1)</script> > resto\x00\x07\x1f\x7f\x85\ufeff\u200b\n"
            "Emojis compostos: ▶️ 🛠️ 🇧🇷 👨‍👩‍👧‍👦"
        )
        titulo, desc = publicar_youtube.sanitizar_metadados_youtube(titulo_bruto, desc_bruta)

        for proibido in ("<", ">", "->", "-->", "=>", "<-", "<--", "\x00", "\x07", "\x1f", "\x7f", "\x85", "\ufeff", "\u200b"):
            self.assertNotIn(proibido, desc)
        for proibido_t in ("<", ">", "\x00", "\n"):
            self.assertNotIn(proibido_t, titulo)

        self.assertIn("→", desc)
        self.assertIn("←", desc)
        self.assertIn("\n\tVoltar", desc)
        self.assertIn("▶️", desc)
        self.assertIn("🛠️", desc)
        self.assertIn("🇧🇷", desc)
        self.assertIn("👨‍👩‍👧‍👦", desc)
        self.assertIn("👨‍👩‍👧‍👦", titulo)

    def test_sanitizar_metadados_youtube_trunca_descricao_ascii_e_utf8_e_preserva_shorts(self):
        desc_ascii = "A" * 5500
        _, d1 = publicar_youtube.sanitizar_metadados_youtube("Titulo normal", desc_ascii)
        self.assertLessEqual(len(d1), 4900)
        self.assertLessEqual(len(d1.encode("utf-8")), 4900)

        desc_emojis = "🔥" * 2000
        _, d2 = publicar_youtube.sanitizar_metadados_youtube("Titulo normal", desc_emojis)
        self.assertLessEqual(len(d2), 4900)
        self.assertLessEqual(len(d2.encode("utf-8")), 4900)

        desc_acentos = "é" * 5200
        _, d3 = publicar_youtube.sanitizar_metadados_youtube("Titulo normal", desc_acentos)
        self.assertLessEqual(len(d3), 4900)
        self.assertLessEqual(len(d3.encode("utf-8")), 4900)

        titulo_longo_short = ("SENADO APROVA NOVO PACOTE DE MEDIDAS ECONÔMICAS PARA 2027 COM IMPACTO DIRETO NO SALÁRIO MÍNIMO " * 2).strip() + " #Shorts"
        t_short, _ = publicar_youtube.sanitizar_metadados_youtube(titulo_longo_short, "desc")
        self.assertLessEqual(len(t_short), 100)
        self.assertTrue(t_short.endswith("#Shorts"))

        titulo_longo = "X" * 130
        t_longo, _ = publicar_youtube.sanitizar_metadados_youtube(titulo_longo, "desc", preservar_shorts=False)
        self.assertLessEqual(len(t_longo), 100)
        self.assertNotIn("#Shorts", t_longo)

    def test_upload_corrigir_e_ponte_aplicam_sanitizar_metadados_antes_da_api(self):
        with _workspace_isolado() as ws:
            arq = ws["editados_dir"] / "sh1_reelv3.mp4"
            arq.write_bytes(b"mp4data" * 10)
            tarefa = {
                "id": "sh1",
                "tipo": "short",
                "editado_reelv3": True,
                "arquivo_final": f"temp/cortes_editados/{arq.name}",
                "title": "Titulo <teste> -> impacto",
                "resumo_topo_seo": "Topo -> <tag>",
                "texto_publicacao": "Corpo <- <script>",
                "hashtags": "#PoliticaDireta",
            }
            fake_req = MagicMock()
            fake_req.next_chunk.return_value = (None, {"id": "yt_ok_1"})
            fake_yt = MagicMock()
            fake_yt.videos.return_value.insert.return_value = fake_req

            with patch.object(publicar_youtube, "MediaFileUpload", return_value=MagicMock()):
                vid = publicar_youtube.fazer_upload_corte(fake_yt, tarefa, agendar=False, privado=True)

            self.assertEqual(vid, "yt_ok_1")
            insert_kwargs = fake_yt.videos.return_value.insert.call_args.kwargs
            snippet = insert_kwargs["body"]["snippet"]
            self.assertNotIn("<", snippet["title"])
            self.assertNotIn(">", snippet["title"])
            self.assertNotIn("<", snippet["description"])
            self.assertNotIn(">", snippet["description"])
            self.assertNotIn("->", snippet["description"])
            self.assertIn("→", snippet["description"])


class TestCircuitBreakerHttp400(unittest.TestCase):
    def test_http_400_incrementa_tentativas_marca_erro_upload_e_nao_reagenda(self):
        with _workspace_isolado() as ws:
            arq_bad = ws["editados_dir"] / "bad400_1_reelv3.mp4"
            arq_bad.write_bytes(b"mp4_bad" * 10)
            agora = datetime.now()
            futuro = agora + timedelta(days=1)

            tarefas = [
                {
                    "id": "agendado_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_PUBLICADO,
                    "youtube_video_id": "yt_ag_1",
                    "agendado_para_brt": futuro.strftime("%Y-%m-%d %H:%M"),
                    "agendado_para_utc": agendador.brt_para_utc_iso(futuro),
                    "nota_afinidade": 60,
                    "packaging_score": 60,
                    "criado_em": (agora - timedelta(hours=10)).isoformat(timespec="seconds"),
                    "title": "Video ja agendado",
                    "video_path": "20261217_agendado111_v.mp4",
                },
                {
                    "id": "bad400_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_EDITADO_PRONTO,
                    "editado_reelv3": True,
                    "arquivo_final": f"temp/cortes_editados/{arq_bad.name}",
                    "nota_afinidade": 99,
                    "packaging_score": 98,
                    "criado_em": agora.isoformat(timespec="seconds"),
                    "title": "LULA ao vivo urgente agora",
                    "texto_publicacao": "Texto de teste",
                    "hashtags": "#PoliticaDireta",
                    "video_path": "20261217_bad40011111_v.mp4",
                },
            ]
            manifesto.salvar(tarefas)

            fake_yt = MagicMock()
            fake_req = MagicMock()
            fake_req.next_chunk.side_effect = _http_error(400, "invalidDescription", "Invalid description")
            fake_yt.videos.return_value.insert.return_value = fake_req

            # 1a falha HTTP 400 -> tentativas_upload = 1, ainda nao marca erro_upload, zero videos().update()
            with (
                patch.object(publicar_youtube, "obter_servico_youtube", return_value=fake_yt),
                patch.object(publicar_youtube, "MediaFileUpload", return_value=MagicMock()),
                patch.object(sys, "argv", ["publicar_youtube.py", "--todos", "--somente-editados"]),
            ):
                publicar_youtube.main()

            fake_yt.videos.return_value.update.assert_not_called()
            disco1 = {t["id"]: t for t in manifesto.carregar()}
            self.assertEqual(disco1["bad400_1"]["tentativas_upload"], 1)
            self.assertIn("invalidDescription", disco1["bad400_1"]["erro_upload_ultimo"])
            self.assertEqual(disco1["bad400_1"]["status"], manifesto.STATUS_EDITADO_PRONTO)

            # 2a falha HTTP 400 -> tentativas_upload = 2, status = "erro_upload" e motivo_erro
            with (
                patch.object(publicar_youtube, "obter_servico_youtube", return_value=fake_yt),
                patch.object(publicar_youtube, "MediaFileUpload", return_value=MagicMock()),
                patch.object(sys, "argv", ["publicar_youtube.py", "--todos", "--somente-editados"]),
            ):
                publicar_youtube.main()

            fake_yt.videos.return_value.update.assert_not_called()
            disco2 = {t["id"]: t for t in manifesto.carregar()}
            self.assertEqual(disco2["bad400_1"]["tentativas_upload"], 2)
            self.assertEqual(disco2["bad400_1"]["status"], "erro_upload")
            self.assertIn("invalidDescription", disco2["bad400_1"]["motivo_erro"])

            # 3a execucao -> item em erro_upload nunca mais entra no fluxo de upload
            fake_yt.videos.return_value.insert.reset_mock()
            with (
                patch.object(publicar_youtube, "obter_servico_youtube", return_value=fake_yt),
                patch.object(sys, "argv", ["publicar_youtube.py", "--todos", "--somente-editados"]),
            ):
                with self.assertRaises(SystemExit) as cm:
                    publicar_youtube.main()
            self.assertEqual(cm.exception.code, 0)
            fake_yt.videos.return_value.insert.assert_not_called()

    def test_quota_exceeded_403_nao_aciona_circuit_breaker_e_validar_upload_local_rejeita_arquivo_ausente(self):
        with _workspace_isolado() as ws:
            arq = ws["editados_dir"] / "q403_1_reelv3.mp4"
            arq.write_bytes(b"mp4_ok" * 10)
            tarefa = {
                "id": "q403_1",
                "tipo": "short",
                "status": manifesto.STATUS_EDITADO_PRONTO,
                "editado_reelv3": True,
                "arquivo_final": f"temp/cortes_editados/{arq.name}",
                "criado_em": datetime.now().isoformat(timespec="seconds"),
                "title": "Teste cota",
                "video_path": "20261217_q4031111111_v.mp4",
            }
            manifesto.salvar([tarefa])

            fake_yt = MagicMock()
            fake_req = MagicMock()
            fake_req.next_chunk.side_effect = _http_error(403, "quotaExceeded", "Quota exceeded")
            fake_yt.videos.return_value.insert.return_value = fake_req

            with (
                patch.object(publicar_youtube, "obter_servico_youtube", return_value=fake_yt),
                patch.object(publicar_youtube, "MediaFileUpload", return_value=MagicMock()),
                patch.object(sys, "argv", ["publicar_youtube.py", "--todos", "--somente-editados"]),
            ):
                publicar_youtube.main()

            disco = manifesto.carregar()[0]
            self.assertEqual(disco["status"], manifesto.STATUS_EDITADO_PRONTO)
            self.assertNotIn("tentativas_upload", disco)

            ok, motivo, _ = publicar_youtube.validar_upload_local(
                {"id": "missing_1", "arquivo_final": "temp/cortes_editados/inexistente.mp4", "title": "Oi"}
            )
            self.assertFalse(ok)
            self.assertTrue(motivo)


class TestReagendamentoDesativadoPorPadraoEProtegido(unittest.TestCase):
    def test_reagendamento_desativado_por_padrao_e_respeita_trava_1_reagendamento(self):
        with _workspace_isolado() as ws:
            arq = ws["editados_dir"] / "hot_1_reelv3.mp4"
            arq.write_bytes(b"mp4_hot" * 10)
            agora = datetime.now()
            tarefas = [
                {
                    "id": "hot_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_EDITADO_PRONTO,
                    "editado_reelv3": True,
                    "arquivo_final": f"temp/cortes_editados/{arq.name}",
                    "nota_afinidade": 99,
                    "packaging_score": 98,
                    "criado_em": agora.isoformat(timespec="seconds"),
                    "title": "LULA ao vivo urgente agora",
                    "video_path": "20261217_hot11111111_v.mp4",
                }
            ]
            manifesto.salvar(tarefas)

            with (
                patch("reagendador_youtube.reorganizar_grade_youtube") as mock_reorg,
                patch.object(
                    sys,
                    "argv",
                    ["publicar_youtube.py", "--todos", "--por-dia", "2", "--limite", "2", "--somente-editados", "--sem-longos", "--dry-run"],
                ),
            ):
                with self.assertRaises(SystemExit) as cm:
                    publicar_youtube.main()
            self.assertEqual(cm.exception.code, 0)
            mock_reorg.assert_not_called()

        # Agora testa trava reagendamentos_count >= 1 e validador_novo falhando em reagendador_youtube
        agora_fixo = datetime(2026, 12, 18, 10, 0, 0)
        fut1 = datetime(2026, 12, 19, 11, 30, 0)
        fut2 = datetime(2026, 12, 19, 17, 30, 0)
        manifesto_base = [
            {
                "id": "ag_ja_movido",
                "tipo": "short",
                "status": "publicado",
                "youtube_video_id": "yt_movido",
                "agendado_para_brt": fut1.strftime("%Y-%m-%d %H:%M"),
                "agendado_para_utc": agendador.brt_para_utc_iso(fut1),
                "nota_afinidade": 70,
                "packaging_score": 70,
                "criado_em": "2026-12-16T10:00:00",
                "reagendamentos_count": 1,
                "title": "Ja reagendado uma vez",
                "video_path": "v_mov.mp4",
            },
            {
                "id": "ag_nunca_movido",
                "tipo": "short",
                "status": "publicado",
                "youtube_video_id": "yt_nunca",
                "agendado_para_brt": fut2.strftime("%Y-%m-%d %H:%M"),
                "agendado_para_utc": agendador.brt_para_utc_iso(fut2),
                "nota_afinidade": 70,
                "packaging_score": 70,
                "criado_em": "2026-12-16T10:00:00",
                "title": "Nunca reagendado",
                "video_path": "v_nunca.mp4",
            },
        ]
        novos = [
            {
                "id": "novo_quente_1",
                "tipo": "short",
                "status": "editado_pronto",
                "nota_afinidade": 99,
                "packaging_score": 98,
                "criado_em": "2026-12-18T09:30:00",
                "title": "LULA e Janones ao vivo",
                "video_path": "v_novo.mp4",
            }
        ]

        # Se validador_novo rejeitar o novo corte, nao deve reagendar ninguem
        with patch.object(reagendador_youtube, "atualizar_horario_youtube") as mock_up:
            rems_invalidos = reagendador_youtube.reorganizar_grade_youtube(
                tarefas_manifesto=manifesto_base,
                cortes_novos_renderizados=novos,
                youtube=MagicMock(),
                simular=False,
                agora=agora_fixo,
                por_dia=2,
                validador_novo=lambda item: (False, "arquivo ausente"),
            )
        self.assertEqual(rems_invalidos, [])
        mock_up.assert_not_called()

        # Com validador_novo valido: ignora ag_ja_movido (reagendamentos_count=1), move ag_nunca_movido e grava reagendamentos_count=1
        salvos = {}
        with (
            patch.object(reagendador_youtube, "atualizar_horario_youtube", return_value=True) as mock_up_ok,
            patch.object(reagendador_youtube.manifesto, "atualizar_campos", side_effect=lambda u: salvos.update(u) or len(u)),
        ):
            rems = reagendador_youtube.reorganizar_grade_youtube(
                tarefas_manifesto=manifesto_base,
                cortes_novos_renderizados=novos,
                youtube=MagicMock(),
                simular=False,
                agora=agora_fixo,
                por_dia=2,
                validador_novo=lambda item: (True, None),
            )
        self.assertEqual(len(rems), 1)
        self.assertEqual(rems[0]["corte_antigo"]["id"], "ag_nunca_movido")
        self.assertEqual(salvos["ag_nunca_movido"]["reagendamentos_count"], 1)
        mock_up_ok.assert_called_once()

        # Segunda tentativa: ag_nunca_movido agora tem reagendamentos_count=1 e deve ser bloqueado
        novos2 = [dict(novos[0], id="novo_quente_2")]
        with patch.object(reagendador_youtube, "atualizar_horario_youtube") as mock_up_2:
            rems2 = reagendador_youtube.reorganizar_grade_youtube(
                tarefas_manifesto=manifesto_base,
                cortes_novos_renderizados=novos2,
                youtube=MagicMock(),
                simular=False,
                agora=agora_fixo,
                por_dia=2,
                validador_novo=lambda item: (True, None),
            )
        self.assertEqual(rems2, [])
        mock_up_2.assert_not_called()


class TestFlagSemLongos(unittest.TestCase):
    def test_sem_longos_ignora_tipo_longo_e_modo_16x9_longo_e_publica_apenas_shorts(self):
        with _workspace_isolado() as ws:
            mp4_longo1 = ws["output_dir"] / "corte_longo1_x.mp4"
            mp4_longo2 = ws["output_dir"] / "corte_longo2_x.mp4"
            mp4_s1 = ws["editados_dir"] / "sh_1_reelv3.mp4"
            mp4_s2 = ws["editados_dir"] / "sh_2_reelv3.mp4"
            for p in (mp4_longo1, mp4_longo2, mp4_s1, mp4_s2):
                p.write_bytes(b"mp4_ok" * 10)

            agora = datetime.now().isoformat(timespec="seconds")
            tarefas = [
                {
                    "id": "longo_tipo",
                    "tipo": "longo",
                    "status": manifesto.STATUS_RENDERIZADO,
                    "arquivo_final": f"cortes_prontos/{mp4_longo1.name}",
                    "criado_em": agora,
                    "nota_afinidade": 99,
                    "title": "Longo por tipo",
                },
                {
                    "id": "longo_modo",
                    "modo": "16x9_longo",
                    "status": manifesto.STATUS_RENDERIZADO,
                    "arquivo_final": f"cortes_prontos/{mp4_longo2.name}",
                    "criado_em": agora,
                    "nota_afinidade": 99,
                    "title": "Longo por modo",
                },
                {
                    "id": "sh_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_EDITADO_PRONTO,
                    "editado_reelv3": True,
                    "arquivo_final": f"temp/cortes_editados/{mp4_s1.name}",
                    "criado_em": agora,
                    "nota_afinidade": 92,
                    "title": "Short 1",
                },
                {
                    "id": "sh_2",
                    "tipo": "short",
                    "status": manifesto.STATUS_EDITADO_PRONTO,
                    "editado_reelv3": True,
                    "arquivo_final": f"temp/cortes_editados/{mp4_s2.name}",
                    "criado_em": agora,
                    "nota_afinidade": 91,
                    "title": "Short 2",
                },
            ]
            manifesto.salvar(tarefas)

            buf = io.StringIO()
            with (
                patch("reagendador_youtube.reorganizar_grade_youtube") as mock_reorg,
                patch.object(
                    sys,
                    "argv",
                    ["publicar_youtube.py", "--todos", "--por-dia", "2", "--limite", "2", "--somente-editados", "--sem-longos", "--dry-run"],
                ),
                contextlib.redirect_stdout(buf),
            ):
                with self.assertRaises(SystemExit) as cm:
                    publicar_youtube.main()

            self.assertEqual(cm.exception.code, 0)
            mock_reorg.assert_not_called()
            saida = buf.getvalue()
            self.assertIn("sh_1", saida)
            self.assertIn("sh_2", saida)
            self.assertNotIn("longo_tipo", saida)
            self.assertNotIn("longo_modo", saida)
            self.assertNotIn("[LONGO 16:9]", saida)

            # Sem --sem-longos, o longo continua elegivel normalmente
            buf_com_longo = io.StringIO()
            with (
                patch.object(
                    sys,
                    "argv",
                    ["publicar_youtube.py", "--todos", "--por-dia", "2", "--limite", "2", "--somente-editados", "--dry-run"],
                ),
                contextlib.redirect_stdout(buf_com_longo),
            ):
                with self.assertRaises(SystemExit) as cm2:
                    publicar_youtube.main()
            self.assertEqual(cm2.exception.code, 0)
            self.assertIn("[LONGO 16:9]", buf_com_longo.getvalue())

    def test_pipeline_youtube_repassa_sem_longos_apenas_quando_solicitado(self):
        with _workspace_isolado():
            etapas = []

            def fake_exec(nome, cmd, log_file, obrigatoria=False):
                etapas.append(list(cmd))
                return True

            with (
                patch.object(pipeline_youtube, "_executar_etapa", side_effect=fake_exec),
                patch.object(sys, "argv", ["pipeline_youtube.py", "--fase", "publicar", "--sem-longos"]),
            ):
                pipeline_youtube.main()

            cmd_pub = [c[1:] for c in etapas if Path(c[1]).name == "publicar_youtube.py"][0]
            self.assertIn("--sem-longos", cmd_pub)


class TestPonteJanela48h(unittest.TestCase):
    def test_ponte_bloqueia_shorts_com_menos_de_48h_e_aplica_apos_48h(self):
        agora_utc = datetime(2026, 12, 18, 12, 0, 0)

        def _mk_short(sid: str, horas_atras: int, views: int = 500):
            dt = agora_utc - timedelta(hours=horas_atras)
            return {
                "id": sid,
                "tipo": "corte",
                "status": manifesto.STATUS_PUBLICADO,
                "youtube_video_id": f"yt_{sid}",
                "video_path": "20261215_PYQz0d1BOho_v.mp4",
                "title": f"Short {sid} <urgente>",
                "categoria_editorial": "POLITICA_BRASILIA",
                "agendado_para_utc": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "metricas_yt": {"views": views},
                "tags_seo": ["lula", "senado", "reforma"],
            }

        longo = {
            "id": "longo_ref",
            "tipo": "longo",
            "status": manifesto.STATUS_PUBLICADO,
            "youtube_video_id": "yt_longo_ref",
            "video_path": "20261215_PYQz0d1BOho_v.mp4",
            "title": "Analise completa -> Senado <2027>",
            "categoria_editorial": "POLITICA_BRASILIA",
            "agendado_para_utc": (agora_utc - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "metricas_yt": {"views": 10},
            "tags_seo": ["lula", "senado", "reforma"],
        }

        short_12h = _mk_short("s12h", horas_atras=12, views=2000)
        short_47h = _mk_short("s47h", horas_atras=47, views=1800)
        short_49h = _mk_short("s49h", horas_atras=49, views=1500)
        extras = [_mk_short(f"ext_{i}", horas_atras=72, views=60 + i) for i in range(9)]
        for e in extras:
            e["video_path"] = f"20261214_EXT{e['id'][-1]:08}_v.mp4"

        with _workspace_isolado():
            yt_mock = MagicMock()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                res_block = psl.aplicar_pontes(
                    yt_mock,
                    [short_12h, short_47h, longo] + extras[:4],
                    max_ops=3,
                    simular=False,
                    agora=agora_utc,
                )
            self.assertEqual(res_block["aplicadas"], 0)
            self.assertEqual(res_block["puladas_janela_48h"], 1)
            self.assertIn("puladas_janela_48h", buf.getvalue())
            yt_mock.videos.assert_not_called()

            # Short com 49h deve aplicar ponte e sanitizar title/description antes de videos().update()
            yt_ok = MagicMock()
            yt_ok.playlists.return_value.insert.return_value.execute.return_value = {"id": "pl_123"}
            yt_ok.videos.return_value.list.return_value.execute.return_value = {
                "items": [
                    {
                        "id": "yt_s49h",
                        "snippet": {
                            "title": "Titulo <teste> -> 49h",
                            "description": "Descricao original -> <tag>",
                            "categoryId": "25",
                        },
                    }
                ]
            }
            manifesto.salvar([short_49h, longo] + extras)
            res_ok = psl.aplicar_pontes(
                yt_ok,
                [short_49h, longo] + extras,
                max_ops=3,
                simular=False,
                agora=agora_utc,
            )
            self.assertEqual(res_ok["aplicadas"], 1)
            self.assertEqual(res_ok["puladas_janela_48h"], 0)
            update_body = yt_ok.videos.return_value.update.call_args.kwargs["body"]
            self.assertNotIn("<", update_body["snippet"]["title"])
            self.assertNotIn(">", update_body["snippet"]["title"])
            self.assertNotIn("<", update_body["snippet"]["description"])
            self.assertNotIn(">", update_body["snippet"]["description"])
            self.assertNotIn("->", update_body["snippet"]["description"])

            # Fallback via snippet.publishedAt da API quando o manifesto nao tem timestamp
            short_sem_dt = {
                "id": "s_sem_dt",
                "tipo": "corte",
                "status": manifesto.STATUS_PUBLICADO,
                "youtube_video_id": "yt_sem_dt",
                "video_path": "20261215_PYQz0d1BOho_v.mp4",
                "title": "Short sem data no manifesto",
                "categoria_editorial": "POLITICA_BRASILIA",
                "metricas_yt": {"views": 5000},
                "tags_seo": ["lula", "senado", "reforma"],
            }
            yt_fallback = MagicMock()
            yt_fallback.videos.return_value.list.return_value.execute.return_value = {
                "items": [
                    {
                        "id": "yt_sem_dt",
                        "snippet": {
                            "title": "Short sem data",
                            "description": "Desc",
                            "categoryId": "25",
                            "publishedAt": (agora_utc - timedelta(hours=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                    }
                ]
            }
            res_fb = psl.aplicar_pontes(
                yt_fallback,
                [short_sem_dt, longo] + extras,
                max_ops=3,
                simular=False,
                agora=agora_utc,
            )
            self.assertEqual(res_fb["aplicadas"], 0)
            self.assertEqual(res_fb["puladas_janela_48h"], 1)
            yt_fallback.videos.return_value.update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
