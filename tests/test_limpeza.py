import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import limpeza
import manifesto


class TestLimpezaOriginais(unittest.TestCase):
    def _criar_ambiente(self, tmp: str):
        base = Path(tmp)
        temp_dir = base / "temp"
        out_dir = base / "cortes_prontos"
        temp_dir.mkdir()
        out_dir.mkdir()
        hist = base / "historico_srt_analisados.txt"
        return base, temp_dir, out_dir, hist

    def test_remove_original_analisado_com_cortes_renderizados_validos_e_mantem_srt(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, temp_dir, out_dir, hist = self._criar_ambiente(tmp)
            vid = temp_dir / "20261201_abc12345678_debate.mp4"
            srt = temp_dir / "20261201_abc12345678_debate.srt"
            corte = out_dir / "corte_abc12345678_1_vertical_tela_cheia_debate.mp4"
            vid.write_bytes(b"0" * 1024)
            srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nOi\n", encoding="utf-8")
            corte.write_bytes(b"1" * 512)
            hist.write_text(f"{srt.name}\n", encoding="utf-8")
            tarefas = [{
                "id": "abc12345678_1",
                "video_path": vid.name,
                "status": manifesto.STATUS_RENDERIZADO,
                "arquivo_final": f"cortes_prontos/{corte.name}",
            }]
            res = limpeza.limpar_videos_originais(
                tarefas, temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=False
            )
            self.assertEqual(res["removidos"], 1)
            self.assertEqual(res["bytes_liberados"], 1024)
            self.assertFalse(vid.exists())
            self.assertTrue(srt.exists())

    def test_remove_original_vetado_sem_tarefas_no_manifesto(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, temp_dir, out_dir, hist = self._criar_ambiente(tmp)
            vid = temp_dir / "20261201_vet12345678_coral.mp4"
            srt = temp_dir / "20261201_vet12345678_coral.srt"
            vid.write_bytes(b"0" * 2048)
            srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nCoral\n", encoding="utf-8")
            hist.write_text(f"{srt.name}\n", encoding="utf-8")
            res = limpeza.limpar_videos_originais(
                [], temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=False
            )
            self.assertEqual(res["removidos"], 1)
            self.assertFalse(vid.exists())
            self.assertTrue(srt.exists())

    def test_preserva_original_nao_analisado_ou_com_tarefa_pendente(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, temp_dir, out_dir, hist = self._criar_ambiente(tmp)
            v_novo = temp_dir / "20261202_nov12345678_novo.mp4"
            v_pend = temp_dir / "20261202_pen12345678_pend.mp4"
            v_novo.write_bytes(b"0" * 100)
            v_pend.write_bytes(b"0" * 100)
            hist.write_text("20261202_pen12345678_pend.srt\n", encoding="utf-8")
            tarefas = [{"id": "pen12345678_1", "video_path": v_pend.name, "status": manifesto.STATUS_PENDENTE}]
            res = limpeza.limpar_videos_originais(
                tarefas, temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=False
            )
            self.assertEqual(res["removidos"], 0)
            self.assertTrue(v_novo.exists())
            self.assertTrue(v_pend.exists())

    def test_preserva_original_se_corte_renderizado_ausente_ou_vazio_0_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, temp_dir, out_dir, hist = self._criar_ambiente(tmp)
            v_zero = temp_dir / "20261202_zer12345678_zero.mp4"
            v_miss = temp_dir / "20261202_mis12345678_miss.mp4"
            v_zero.write_bytes(b"0" * 100)
            v_miss.write_bytes(b"0" * 100)
            (out_dir / "corte_zer12345678_1_v.mp4").write_bytes(b"")
            hist.write_text("20261202_zer12345678_zero.srt\n20261202_mis12345678_miss.srt\n", encoding="utf-8")
            tarefas = [
                {"id": "zer12345678_1", "video_path": v_zero.name, "status": manifesto.STATUS_RENDERIZADO, "arquivo_final": "cortes_prontos/corte_zer12345678_1_v.mp4"},
                {"id": "mis12345678_1", "video_path": v_miss.name, "status": manifesto.STATUS_RENDERIZADO, "arquivo_final": "cortes_prontos/corte_mis12345678_1_v.mp4"},
            ]
            res = limpeza.limpar_videos_originais(
                tarefas, temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=False
            )
            self.assertEqual(res["removidos"], 0)
            self.assertTrue(v_zero.exists())
            self.assertTrue(v_miss.exists())

    def test_simular_nao_deleta_e_permission_error_nao_aborta(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, temp_dir, out_dir, hist = self._criar_ambiente(tmp)
            v1 = temp_dir / "20261201_sim12345678_a.mp4"
            v2 = temp_dir / "20261201_sim22345678_b.mp4"
            v1.write_bytes(b"0" * 500)
            v2.write_bytes(b"0" * 700)
            hist.write_text("20261201_sim12345678_a.srt\n20261201_sim22345678_b.srt\n", encoding="utf-8")
            res_sim = limpeza.limpar_videos_originais(
                [], temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=True
            )
            self.assertEqual(res_sim["removidos"], 2)
            self.assertEqual(res_sim["bytes_liberados"], 1200)
            self.assertTrue(v1.exists() and v2.exists())

            orig_unlink = Path.unlink
            def unlink_falha_v1(self_path, *a, **kw):
                if self_path.name == v1.name:
                    raise PermissionError("locked")
                return orig_unlink(self_path, *a, **kw)

            with patch.object(Path, "unlink", autospec=True, side_effect=unlink_falha_v1):
                res_err = limpeza.limpar_videos_originais(
                    [], temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=False
                )
            self.assertEqual(res_err["removidos"], 1)
            self.assertEqual(res_err["erros"], 1)
            self.assertTrue(v1.exists())
            self.assertFalse(v2.exists())
