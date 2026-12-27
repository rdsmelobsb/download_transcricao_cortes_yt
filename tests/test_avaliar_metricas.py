import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import avaliar_metricas
import manifesto


class TestAvaliarMetricas(unittest.TestCase):
    def test_esta_agendado_no_futuro_para_utc_publishAt_brt_passado_e_sem_data(self):
        agora_brt = datetime(2026, 12, 5, 22, 30, 0)
        agora_utc = agora_brt + timedelta(hours=3)  # 2026-12-06 01:30:00 UTC

        self.assertTrue(
            avaliar_metricas.esta_agendado_no_futuro(
                {"agendado_para_utc": "2026-12-06T11:30:00Z"},
                agora_utc=agora_utc,
                agora_brt=agora_brt,
            )
        )
        self.assertTrue(
            avaliar_metricas.esta_agendado_no_futuro(
                {"publishAt": "2026-12-06T11:30:00.000Z"},
                agora_utc=agora_utc,
                agora_brt=agora_brt,
            )
        )
        self.assertTrue(
            avaliar_metricas.esta_agendado_no_futuro(
                {"agendado_para_brt": "2026-12-06 08:30"},
                agora_utc=agora_utc,
                agora_brt=agora_brt,
            )
        )
        self.assertFalse(
            avaliar_metricas.esta_agendado_no_futuro(
                {"agendado_para_utc": "2026-12-05T23:00:00Z", "agendado_para_brt": "2026-12-05 20:00"},
                agora_utc=agora_utc,
                agora_brt=agora_brt,
            )
        )
        self.assertFalse(
            avaliar_metricas.esta_agendado_no_futuro(
                {"id": "sem_data"},
                agora_utc=agora_utc,
                agora_brt=agora_brt,
            )
        )

    def test_auditar_ignora_futuros_e_consulta_publicos_em_lotes_via_api(self):
        agora = datetime(2026, 12, 5, 22, 30, 0)
        tarefas = [
            {
                "id": "fut_1",
                "status": manifesto.STATUS_PUBLICADO,
                "youtube_video_id": "vid_futuro",
                "agendado_para_utc": "2026-12-06T11:30:00Z",
                "agendado_para_brt": "2026-12-06 08:30",
                "title": "Futuro",
                "start": 0,
                "end": 60,
            },
            {
                "id": "pub_1",
                "status": manifesto.STATUS_PUBLICADO,
                "youtube_video_id": "vid_pub_1",
                "agendado_para_utc": "2026-12-05T14:30:00Z",
                "agendado_para_brt": "2026-12-05 11:30",
                "title": "Público 1",
                "titulo_capa": "UTILIDADE PÚBLICA: TESTE",
                "horario_sugerido": "11:30",
                "start": 0,
                "end": 70,
            },
            {
                "id": "priv_1",
                "status": manifesto.STATUS_PUBLICADO,
                "youtube_video_id": "vid_priv_1",
                "title": "Privado sem data",
                "start": 0,
                "end": 65,
            },
            {
                "id": "aus_1",
                "status": manifesto.STATUS_PUBLICADO,
                "youtube_video_id": "vid_ausente",
                "title": "Removido",
                "start": 0,
                "end": 65,
            },
        ]

        chamadas_ids = []

        def fake_list(**kwargs):
            chamadas_ids.append(kwargs["id"].split(","))
            resp = {
                "items": [
                    {
                        "id": "vid_pub_1",
                        "status": {"privacyStatus": "public"},
                        "statistics": {"viewCount": "321", "likeCount": "15", "commentCount": "2"},
                    },
                    {
                        "id": "vid_priv_1",
                        "status": {"privacyStatus": "private"},
                        "statistics": {},
                    },
                ]
            }
            m = MagicMock()
            m.execute.return_value = resp
            return m

        mock_yt = MagicMock()
        mock_yt.videos.return_value.list.side_effect = fake_list

        with (
            patch.object(avaliar_metricas, "_obter_servico_youtube_silencioso", return_value=mock_yt),
            patch.object(avaliar_metricas, "extrair_metricas_video") as mock_ytdlp,
        ):
            _, resultados = avaliar_metricas.auditar_cortes_youtube(
                tarefas, silencioso=True, usar_api=True, agora=agora
            )

        mock_ytdlp.assert_not_called()
        # O vídeo futuro NÃO foi incluído na chamada da API!
        self.assertEqual(chamadas_ids, [["vid_pub_1", "vid_priv_1", "vid_ausente"]])

        por_id = {r["id"]: r for r in resultados}
        self.assertEqual(por_id["fut_1"]["status_video"], "agendado")
        self.assertEqual(por_id["fut_1"]["views"], 0)
        self.assertEqual(por_id["pub_1"]["status_video"], "publico")
        self.assertEqual(por_id["pub_1"]["views"], 321)
        self.assertEqual(por_id["pub_1"]["likes"], 15)
        self.assertEqual(por_id["pub_1"]["comments"], 2)
        self.assertEqual(por_id["priv_1"]["status_video"], "agendado")
        self.assertEqual(por_id["aus_1"]["status_video"], "indisponivel")

        padroes = avaliar_metricas.analisar_padroes_vencedores(resultados)
        self.assertEqual(padroes["total_auditados"], 4)
        self.assertEqual(padroes["total_publicos"], 1)
        self.assertEqual(padroes["total_agendados"], 2)

    def test_fallback_ytdlp_usa_cookies_e_logger_silencioso_quando_api_indisponivel(self):
        agora = datetime(2026, 12, 5, 22, 30, 0)
        tarefas = [
            {
                "id": "pub_2",
                "status": manifesto.STATUS_PUBLICADO,
                "youtube_video_id": "vid_pub_2",
                "agendado_para_utc": "2026-12-05T11:30:00Z",
                "title": "Fallback",
                "start": 0,
                "end": 60,
            }
        ]
        opcoes_capturadas = []

        class FakeYDL:
            def __init__(self, opts):
                opcoes_capturadas.append(opts)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                return {"view_count": 77, "like_count": 4, "comment_count": 1}

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cookies = base / "cookies.txt"
            cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

            with (
                patch.object(avaliar_metricas, "BASE_DIR", base),
                patch.object(avaliar_metricas, "_obter_servico_youtube_silencioso", return_value=None),
                patch.object(avaliar_metricas.yt_dlp, "YoutubeDL", FakeYDL),
            ):
                _, resultados = avaliar_metricas.auditar_cortes_youtube(
                    tarefas, silencioso=True, usar_api=True, agora=agora
                )

        self.assertEqual(len(opcoes_capturadas), 1)
        opts = opcoes_capturadas[0]
        self.assertEqual(opts.get("cookiefile"), str(cookies))
        self.assertIn("logger", opts)
        self.assertEqual(resultados[0]["views"], 77)
        self.assertEqual(resultados[0]["status_video"], "publico")

    def test_obter_servico_silencioso_loga_aviso_quando_refresh_falha(self):
        import contextlib
        import io
        from google.oauth2.credentials import Credentials

        creds_exp = MagicMock()
        creds_exp.valid = False
        creds_exp.expired = True
        creds_exp.refresh_token = "fake_refresh"
        creds_exp.refresh.side_effect = RuntimeError("invalid_grant: Token has been expired or revoked.")

        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp) / "token.json"
            token.write_text("{}", encoding="utf-8")
            with (
                patch.object(avaliar_metricas, "TOKEN_FILE", token),
                patch.object(Credentials, "from_authorized_user_file", return_value=creds_exp),
                contextlib.redirect_stdout(buf),
            ):
                srv = avaliar_metricas._obter_servico_youtube_silencioso()

        self.assertIsNone(srv)
        saida = buf.getvalue()
        self.assertIn("fallback yt-dlp", saida)
        self.assertIn("invalid_grant", saida)


if __name__ == "__main__":
    unittest.main()
