import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import googleapiclient.errors

import agendador
import manifesto
import publicar_youtube


def _http_error(status: int, reason: str = "error") -> googleapiclient.errors.HttpError:
    resp = SimpleNamespace(status=status, reason=reason)
    body = json.dumps({"error": {"code": status, "message": reason}}).encode("utf-8")
    return googleapiclient.errors.HttpError(resp, body)


class TestRemoverVideoYoutube(unittest.TestCase):
    def _fixture_manifesto(self) -> list[dict]:
        return [
            {
                "id": "longo_SLPsUhsl1JM_1",
                "tipo": "longo",
                "video_path": "20261205_SLPsUhsl1JM_Regina_Dalcastagne_livro.mp4",
                "title": "A verdadeira história do Brasil revelada pela literatura",
                "status": manifesto.STATUS_PUBLICADO,
                "youtube_video_id": "QMGpshTYIfI",
                "youtube_url": "https://youtube.com/watch?v=QMGpshTYIfI",
                "agendado_para_brt": "2026-12-09 11:30",
                "agendado_para_utc": "2026-12-09T14:30:00Z",
            },
            {
                "id": "JgZIN_Nz2vM_2",
                "tipo": "short",
                "video_path": "20261204_JgZIN_Nz2vM_A_Voz_do_Brasil.mp4",
                "title": "Governo amplia adicional",
                "status": manifesto.STATUS_PUBLICADO,
                "youtube_video_id": "qKIcvUdy4pc",
                "youtube_url": "https://youtube.com/shorts/qKIcvUdy4pc",
                "agendado_para_brt": "2026-12-09 14:30",
                "agendado_para_utc": "2026-12-09T17:30:00Z",
            },
        ]

    def test_remover_video_youtube_deleta_na_api_libera_slot_e_registra_veto(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            manifesto_file = tmp / "tarefas_corte.json"
            vetados_file = tmp / "videos_vetados.json"
            manifesto_file.write_text(
                json.dumps(self._fixture_manifesto(), ensure_ascii=False),
                encoding="utf-8",
            )

            youtube_mock = MagicMock()
            youtube_mock.videos.return_value.delete.return_value.execute.return_value = None

            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(manifesto, "TEMP_DIR", tmp),
                patch.object(manifesto, "MANIFESTO_FILE", manifesto_file),
                patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file),
            ):
                res = publicar_youtube.remover_video_youtube(
                    youtube_video_id="QMGpshTYIfI",
                    motivo="fuga_editorial_literatura",
                    simular=False,
                    youtube_service=youtube_mock,
                )
                tarefas_pos = manifesto.carregar()
                veto = manifesto.video_esta_vetado("20261205_SLPsUhsl1JM_Regina_Dalcastagne_livro.mp4")

            youtube_mock.videos.return_value.delete.assert_called_once_with(id="QMGpshTYIfI")
            self.assertTrue(res["api_removido"])
            self.assertFalse(res["ja_inexistente_api"])
            self.assertEqual(res["tarefas_atualizadas"], ["longo_SLPsUhsl1JM_1"])
            self.assertEqual(res["slots_liberados"], ["2026-12-09 11:30"])
            self.assertEqual(res["videos_vetados"], ["SLPsUhsl1JM"])

            alvo = next(t for t in tarefas_pos if t["id"] == "longo_SLPsUhsl1JM_1")
            self.assertEqual(alvo["status"], manifesto.STATUS_DESCARTADO)
            self.assertIsNone(alvo["youtube_video_id"])
            self.assertIsNone(alvo["youtube_url"])
            self.assertIsNone(alvo["agendado_para_brt"])
            self.assertIsNone(alvo["agendado_para_utc"])
            self.assertEqual(alvo["youtube_video_id_removido"], "QMGpshTYIfI")
            self.assertTrue(alvo["removido_youtube_em"])

            ocupados = agendador.extrair_slots_ocupados(
                tarefas_pos, agora=datetime(2026, 12, 6, 12, 0)
            )
            self.assertEqual(ocupados, [datetime(2026, 12, 9, 14, 30)])

            self.assertIsNotNone(veto)
            assert veto is not None
            self.assertEqual(veto["origem"], "publicar_youtube")

    def test_remover_video_youtube_trata_404_e_saneia_manifesto(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            manifesto_file = tmp / "tarefas_corte.json"
            vetados_file = tmp / "videos_vetados.json"
            manifesto_file.write_text(
                json.dumps(self._fixture_manifesto(), ensure_ascii=False),
                encoding="utf-8",
            )

            youtube_mock = MagicMock()
            youtube_mock.videos.return_value.delete.return_value.execute.side_effect = _http_error(
                404, "videoNotFound"
            )

            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(manifesto, "TEMP_DIR", tmp),
                patch.object(manifesto, "MANIFESTO_FILE", manifesto_file),
                patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file),
            ):
                res = publicar_youtube.remover_video_youtube(
                    youtube_video_id="QMGpshTYIfI",
                    simular=False,
                    youtube_service=youtube_mock,
                )
                tarefas_pos = manifesto.carregar()

            self.assertFalse(res["api_removido"])
            self.assertTrue(res["ja_inexistente_api"])
            alvo = next(t for t in tarefas_pos if t["id"] == "longo_SLPsUhsl1JM_1")
            self.assertEqual(alvo["status"], manifesto.STATUS_DESCARTADO)
            self.assertIsNone(alvo["agendado_para_brt"])

    def test_remover_video_youtube_nao_altera_manifesto_em_erro_500_da_api(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            manifesto_file = tmp / "tarefas_corte.json"
            vetados_file = tmp / "videos_vetados.json"
            conteudo_orig = json.dumps(self._fixture_manifesto(), ensure_ascii=False)
            manifesto_file.write_text(conteudo_orig, encoding="utf-8")

            youtube_mock = MagicMock()
            youtube_mock.videos.return_value.delete.return_value.execute.side_effect = _http_error(
                500, "backendError"
            )

            with (
                patch.object(manifesto, "TEMP_DIR", tmp),
                patch.object(manifesto, "MANIFESTO_FILE", manifesto_file),
                patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file),
            ):
                with self.assertRaises(googleapiclient.errors.HttpError):
                    publicar_youtube.remover_video_youtube(
                        youtube_video_id="QMGpshTYIfI",
                        simular=False,
                        youtube_service=youtube_mock,
                    )

            self.assertEqual(manifesto_file.read_text(encoding="utf-8"), conteudo_orig)
            self.assertFalse(vetados_file.exists())

    def test_remover_video_youtube_simular_nao_chama_api_nem_altera_arquivos(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            manifesto_file = tmp / "tarefas_corte.json"
            vetados_file = tmp / "videos_vetados.json"
            conteudo_orig = json.dumps(self._fixture_manifesto(), ensure_ascii=False)
            manifesto_file.write_text(conteudo_orig, encoding="utf-8")

            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(manifesto, "TEMP_DIR", tmp),
                patch.object(manifesto, "MANIFESTO_FILE", manifesto_file),
                patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file),
                patch.object(
                    publicar_youtube,
                    "obter_servico_youtube",
                    side_effect=AssertionError("Não deveria autenticar em --simular"),
                ),
                patch.object(
                    sys,
                    "argv",
                    ["publicar_youtube.py", "--remover-video", "QMGpshTYIfI", "--simular"],
                ),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    publicar_youtube.main()

            self.assertEqual(ctx.exception.code, 0)
            self.assertEqual(manifesto_file.read_text(encoding="utf-8"), conteudo_orig)
            self.assertFalse(vetados_file.exists())
            self.assertIn("longo_SLPsUhsl1JM_1", buf.getvalue())
            self.assertIn("2026-12-09 11:30", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
