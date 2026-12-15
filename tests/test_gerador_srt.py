import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import gerador_srt


def _criar_erro_win_4551() -> OSError:
    exc = OSError("[WinError 4551] Uma política de Controle de Aplicativo bloqueou este arquivo: torch.dll")
    exc.winerror = 4551
    return exc


class TestGeradorSrt(unittest.TestCase):
    def test_carregar_modulo_whisper_retenta_em_winerror_4551_e_recupera(self):
        modulo_fake = SimpleNamespace(load_model=MagicMock())
        buf = io.StringIO()

        with (
            patch.object(gerador_srt.time, "sleep") as mock_sleep,
            patch(
                "importlib.import_module",
                side_effect=[_criar_erro_win_4551(), _criar_erro_win_4551(), modulo_fake],
            ) as mock_import,
            redirect_stdout(buf),
        ):
            resultado = gerador_srt.carregar_modulo_whisper(tentativas=3, intervalo_seg=1.5)

        self.assertIs(resultado, modulo_fake)
        self.assertEqual(mock_import.call_count, 3)
        mock_import.assert_called_with("whisper")
        self.assertEqual(mock_sleep.call_count, 2)
        mock_sleep.assert_called_with(1.5)
        saida = buf.getvalue()
        self.assertIn("WinError 4551", saida)

    def test_carregar_modulo_whisper_nao_retenta_outro_erro(self):
        outro_erro = OSError("Erro genérico de I/O")
        outro_erro.winerror = 2

        with (
            patch.object(gerador_srt.time, "sleep") as mock_sleep,
            patch("importlib.import_module", side_effect=outro_erro) as mock_import,
            self.assertRaises(OSError) as ctx,
        ):
            gerador_srt.carregar_modulo_whisper(tentativas=3, intervalo_seg=5.0)

        self.assertIs(ctx.exception, outro_erro)
        self.assertEqual(mock_import.call_count, 1)
        mock_sleep.assert_not_called()

    def test_carregar_modulo_whisper_propaga_apos_esgotar_tentativas_4551(self):
        buf = io.StringIO()

        with (
            patch.object(gerador_srt.time, "sleep") as mock_sleep,
            patch(
                "importlib.import_module",
                side_effect=[_criar_erro_win_4551(), _criar_erro_win_4551(), _criar_erro_win_4551()],
            ) as mock_import,
            redirect_stdout(buf),
            self.assertRaises(OSError) as ctx,
        ):
            gerador_srt.carregar_modulo_whisper(tentativas=3, intervalo_seg=2.0)

        self.assertEqual(getattr(ctx.exception, "winerror", None), 4551)
        self.assertEqual(mock_import.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)
        saida = buf.getvalue()
        self.assertIn("Smart App Control", saida)
        self.assertIn(r"venv\Lib\site-packages\torch\lib", saida)

    def test_transcrever_lote_isola_video_corrompido_e_continua_restante(self):
        v1 = Path("temp/video1.mp4")
        v2 = Path("temp/corrompido.mp4")
        v3 = Path("temp/video3.mp4")
        modelo = MagicMock()
        buf = io.StringIO()

        def fake_transcrever(mod, video, modelo_nome, indice=1, total=1):
            if video == v2:
                raise RuntimeError("Failed to load audio")

        with (
            patch.object(gerador_srt, "transcrever_video", side_effect=fake_transcrever) as mock_transcrever,
            redirect_stdout(buf),
        ):
            sucessos, falhas = gerador_srt.transcrever_lote(modelo, [v1, v2, v3], "small")

        self.assertEqual(sucessos, 2)
        self.assertEqual(len(falhas), 1)
        self.assertEqual(falhas[0][0], v2)
        self.assertIn("Failed to load audio", falhas[0][1])
        self.assertEqual(mock_transcrever.call_count, 3)
        saida = buf.getvalue()
        self.assertIn("corrompido.mp4", saida)
        self.assertIn("Pulando para o próximo vídeo", saida)

    def test_main_sem_videos_pendentes_nao_importa_whisper(self):
        buf = io.StringIO()

        with (
            patch.object(sys, "argv", ["gerador_srt.py", "small"]),
            patch.object(gerador_srt, "encontrar_videos_pendentes", return_value=[]),
            patch.object(gerador_srt, "carregar_modulo_whisper") as mock_carregar,
            patch("importlib.import_module") as mock_import,
            redirect_stdout(buf),
            self.assertRaises(SystemExit) as ctx,
        ):
            gerador_srt.main()

        self.assertEqual(ctx.exception.code, 0)
        mock_carregar.assert_not_called()
        mock_import.assert_not_called()
        self.assertIn("Nenhum vídeo pendente", buf.getvalue())

    def test_main_falha_total_retorna_exit_1_e_parcial_retorna_0(self):
        v1 = Path("temp/a.mp4")
        v2 = Path("temp/b.mp4")
        modelo_fake = MagicMock()
        whisper_fake = SimpleNamespace(load_model=MagicMock(return_value=modelo_fake))

        # Cenário 1: falha total (sucessos == 0) -> exit(1)
        buf_total = io.StringIO()
        with (
            patch.object(sys, "argv", ["gerador_srt.py", "small"]),
            patch.object(gerador_srt, "encontrar_videos_pendentes", return_value=[v1, v2]),
            patch.object(gerador_srt, "carregar_modulo_whisper", return_value=whisper_fake),
            patch.object(
                gerador_srt,
                "transcrever_lote",
                return_value=(0, [(v1, "erro 1"), (v2, "erro 2")]),
            ),
            redirect_stdout(buf_total),
            self.assertRaises(SystemExit) as ctx_total,
        ):
            gerador_srt.main()

        self.assertEqual(ctx_total.exception.code, 1)
        saida_total = buf_total.getvalue()
        self.assertIn("Transcritos: 0 | Falhas: 2", saida_total)
        self.assertIn("a.mp4", saida_total)
        self.assertIn("b.mp4", saida_total)

        # Cenário 2: falha parcial (sucessos > 0) -> exit(0) listando falhas
        buf_parcial = io.StringIO()
        with (
            patch.object(sys, "argv", ["gerador_srt.py", "small"]),
            patch.object(gerador_srt, "encontrar_videos_pendentes", return_value=[v1, v2]),
            patch.object(gerador_srt, "carregar_modulo_whisper", return_value=whisper_fake),
            patch.object(
                gerador_srt,
                "transcrever_lote",
                return_value=(1, [(v2, "Failed to load audio")]),
            ),
            redirect_stdout(buf_parcial),
            self.assertRaises(SystemExit) as ctx_parcial,
        ):
            gerador_srt.main()

        self.assertEqual(ctx_parcial.exception.code, 0)
        saida_parcial = buf_parcial.getvalue()
        self.assertIn("Transcritos: 1 | Falhas: 1", saida_parcial)
        self.assertIn("b.mp4", saida_parcial)


if __name__ == "__main__":
    unittest.main()
