import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.modules.setdefault("whisper", MagicMock())

import gerador_srt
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


class TestLimpezaCortesProntos(unittest.TestCase):
    def _criar_ambiente(self, tmp: str):
        base = Path(tmp)
        out_dir = base / "cortes_prontos"
        out_dir.mkdir()
        return base, out_dir

    def test_remove_short_publicado_youtube_e_kwai_e_atualiza_manifesto(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, out_dir = self._criar_ambiente(tmp)
            corte = out_dir / "corte_s1_1_v.mp4"
            corte.write_bytes(b"1" * 1024)
            tarefas = [{
                "id": "s1_1",
                "tipo": "short",
                "status": manifesto.STATUS_PUBLICADO,
                "publicado_kwai": True,
                "arquivo_final": f"cortes_prontos/{corte.name}",
            }]
            updates_recebidos = {}

            def fake_update(updates):
                updates_recebidos.update(updates)
                return len(updates)

            res = limpeza.limpar_cortes_prontos(
                tarefas, output_dir=out_dir, base_dir=base, simular=False, atualizar_manifesto_fn=fake_update
            )
            self.assertEqual(res["removidos"], 1)
            self.assertEqual(res["bytes_liberados"], 1024)
            self.assertFalse(corte.exists())
            self.assertIn("s1_1", updates_recebidos)
            self.assertEqual(updates_recebidos["s1_1"]["motivo_remocao"], "publicado_youtube_e_kwai")
            self.assertIn("arquivo_removido_em", updates_recebidos["s1_1"])

    def test_preserva_short_apenas_uma_plataforma_dentro_da_janela(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, out_dir = self._criar_ambiente(tmp)
            agora = datetime(2026, 12, 2, 12, 0, 0)
            c_yt = out_dir / "corte_yt_1_v.mp4"
            c_kw = out_dir / "corte_kw_1_v.mp4"
            c_yt.write_bytes(b"1" * 500)
            c_kw.write_bytes(b"1" * 500)
            tarefas = [
                {
                    "id": "yt_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_PUBLICADO,
                    "publicado_kwai": False,
                    "publicado_em": (agora - timedelta(days=3)).isoformat(),
                    "arquivo_final": f"cortes_prontos/{c_yt.name}",
                },
                {
                    "id": "kw_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_RENDERIZADO,
                    "publicado_kwai": True,
                    "arquivo_final": f"cortes_prontos/{c_kw.name}",
                },
            ]
            res = limpeza.limpar_cortes_prontos(
                tarefas, output_dir=out_dir, base_dir=base, simular=False, agora=agora, atualizar_manifesto_fn=lambda u: 0
            )
            self.assertEqual(res["removidos"], 0)
            self.assertTrue(c_yt.exists())
            self.assertTrue(c_kw.exists())

    def test_remove_short_apenas_youtube_apos_7_dias_e_preserva_legado_sem_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, out_dir = self._criar_ambiente(tmp)
            agora = datetime(2026, 12, 2, 12, 0, 0)
            c_old = out_dir / "corte_old_1_v.mp4"
            c_leg = out_dir / "corte_leg_1_v.mp4"
            c_old.write_bytes(b"1" * 600)
            c_leg.write_bytes(b"1" * 600)
            tarefas = [
                {
                    "id": "old_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_PUBLICADO,
                    "publicado_kwai": False,
                    "publicado_em": (agora - timedelta(days=8)).isoformat(),
                    "arquivo_final": f"cortes_prontos/{c_old.name}",
                },
                {
                    "id": "leg_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_PUBLICADO,
                    "publicado_kwai": False,
                    "publicado_em": "invalido",
                    "arquivo_final": f"cortes_prontos/{c_leg.name}",
                },
            ]
            updates_recebidos = {}

            def fake_update(updates):
                updates_recebidos.update(updates)
                return len(updates)

            res = limpeza.limpar_cortes_prontos(
                tarefas, output_dir=out_dir, base_dir=base, simular=False, agora=agora, atualizar_manifesto_fn=fake_update
            )
            self.assertEqual(res["removidos"], 1)
            self.assertFalse(c_old.exists())
            self.assertTrue(c_leg.exists())
            self.assertEqual(updates_recebidos["old_1"]["motivo_remocao"], "expirado_fila_kwai")

    def test_remove_longo_publicado_com_thumbnail_e_quando_so_thumbnail_restou(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, out_dir = self._criar_ambiente(tmp)
            c_longo = out_dir / "corte_lg_1_h.mp4"
            t_longo = out_dir / "thumb_lg_1.jpg"
            t_sozinho = out_dir / "thumb_lg_2.jpg"
            c_longo.write_bytes(b"1" * 1000)
            t_longo.write_bytes(b"2" * 200)
            t_sozinho.write_bytes(b"2" * 300)
            tarefas = [
                {
                    "id": "lg_1",
                    "tipo": "longo",
                    "status": manifesto.STATUS_PUBLICADO,
                    "arquivo_final": f"cortes_prontos/{c_longo.name}",
                    "thumbnail_path": f"cortes_prontos/{t_longo.name}",
                },
                {
                    "id": "lg_2",
                    "tipo": "longo",
                    "status": manifesto.STATUS_PUBLICADO,
                    "arquivo_final": "cortes_prontos/corte_lg_2_inexistente.mp4",
                    "thumbnail_path": f"cortes_prontos/{t_sozinho.name}",
                },
            ]
            res1 = limpeza.limpar_cortes_prontos(
                [tarefas[0]], output_dir=out_dir, base_dir=base, simular=False, atualizar_manifesto_fn=lambda u: len(u)
            )
            self.assertEqual(res1["removidos"], 2)
            self.assertFalse(c_longo.exists())
            self.assertFalse(t_longo.exists())

            res2 = limpeza.limpar_cortes_prontos(
                [tarefas[1]], output_dir=out_dir, base_dir=base, simular=False, atualizar_manifesto_fn=lambda u: len(u)
            )
            self.assertEqual(res2["removidos"], 1)
            self.assertFalse(t_sozinho.exists())

    def test_remove_expirado_timing_e_descartado_afinidade(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, out_dir = self._criar_ambiente(tmp)
            c_exp = out_dir / "corte_exp_1_v.mp4"
            c_desc = out_dir / "corte_desc_1_v.mp4"
            c_exp.write_bytes(b"1" * 400)
            c_desc.write_bytes(b"1" * 400)
            tarefas = [
                {
                    "id": "exp_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_EXPIRADO,
                    "arquivo_final": f"cortes_prontos/{c_exp.name}",
                },
                {
                    "id": "desc_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_DESCARTADO,
                    "arquivo_final": f"cortes_prontos/{c_desc.name}",
                },
            ]
            res = limpeza.limpar_cortes_prontos(
                tarefas, output_dir=out_dir, base_dir=base, simular=False, atualizar_manifesto_fn=lambda u: len(u)
            )
            self.assertEqual(res["removidos"], 2)
            self.assertFalse(c_exp.exists())
            self.assertFalse(c_desc.exists())

    def test_simular_nao_deleta_nem_atualiza_manifesto_e_permission_error_nao_marca_removido(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, out_dir = self._criar_ambiente(tmp)
            c1 = out_dir / "corte_p1_1_v.mp4"
            c2 = out_dir / "corte_p2_1_v.mp4"
            c1.write_bytes(b"1" * 500)
            c2.write_bytes(b"1" * 500)
            tarefas = [
                {
                    "id": "p1_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_EXPIRADO,
                    "arquivo_final": f"cortes_prontos/{c1.name}",
                },
                {
                    "id": "p2_1",
                    "tipo": "short",
                    "status": manifesto.STATUS_EXPIRADO,
                    "arquivo_final": f"cortes_prontos/{c2.name}",
                },
            ]
            chamadas_sim = []
            res_sim = limpeza.limpar_cortes_prontos(
                tarefas,
                output_dir=out_dir,
                base_dir=base,
                simular=True,
                atualizar_manifesto_fn=lambda u: chamadas_sim.append(u) or len(u),
            )
            self.assertEqual(res_sim["removidos"], 2)
            self.assertEqual(len(chamadas_sim), 0)
            self.assertTrue(c1.exists() and c2.exists())

            updates_recebidos = {}

            def fake_update(updates):
                updates_recebidos.update(updates)
                return len(updates)

            orig_unlink = Path.unlink

            def unlink_falha_c1(self_path, *a, **kw):
                if self_path.name == c1.name:
                    raise PermissionError("locked")
                return orig_unlink(self_path, *a, **kw)

            with patch.object(Path, "unlink", autospec=True, side_effect=unlink_falha_c1):
                res_err = limpeza.limpar_cortes_prontos(
                    tarefas,
                    output_dir=out_dir,
                    base_dir=base,
                    simular=False,
                    atualizar_manifesto_fn=fake_update,
                )
            self.assertEqual(res_err["removidos"], 1)
            self.assertEqual(res_err["erros"], 1)
            self.assertTrue(c1.exists())
            self.assertFalse(c2.exists())
            self.assertNotIn("p1_1", updates_recebidos)
            self.assertIn("p2_1", updates_recebidos)


class TestLimpezaTemporariosECli(unittest.TestCase):
    def test_remove_sobras_temporarias_e_preserva_caches_srt_json_e_originais(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_dir = Path(tmp)
            temporarios = [
                "gancho_1.mp4",
                "conteudo_1.mp4",
                "cartela_intro_1.mp4",
                "intro_1.mp3",
                "frame_cartela_intro_1.png",
                "lista_concat_longo.txt",
                "yt_upload_1.mp4",
                "norm_yt_1.mp4",
                "concat_yt_1.txt",
            ]
            preservados = [
                "norm_abertura_16x9.mp4",
                "norm_encerramento_16x9.mp4",
                "norm_selo_9x16.mp4",
                "video.srt",
                "tarefas_corte.json",
                "20261202_abc12345678_orig.mp4",
            ]
            for nome in temporarios + preservados:
                (temp_dir / nome).write_bytes(b"x" * 64)

            res = limpeza.limpar_temporarios_internos(temp_dir=temp_dir, simular=False, ignorar_lock=True)
            self.assertEqual(res["removidos"], 9)
            self.assertEqual(res["bytes_liberados"], 9 * 64)
            for nome in temporarios:
                self.assertFalse((temp_dir / nome).exists(), f"Deveria ter removido {nome}")
            for nome in preservados:
                self.assertTrue((temp_dir / nome).exists(), f"Deveria ter preservado {nome}")

    def test_lock_ativo_pula_temporarios_mas_lock_orfao_e_ignorar_lock_permitem(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_dir = Path(tmp)
            lock_file = temp_dir / ".pipeline_youtube.lock"
            lock_file.write_text("1234", encoding="utf-8")
            alvo = temp_dir / "gancho_1.mp4"
            alvo.write_bytes(b"x" * 32)

            res_bloqueado = limpeza.limpar_temporarios_internos(
                temp_dir=temp_dir, simular=False, ignorar_lock=False, lock_file=lock_file
            )
            self.assertEqual(res_bloqueado["removidos"], 0)
            self.assertTrue(alvo.exists())

            res_ignorado = limpeza.limpar_temporarios_internos(
                temp_dir=temp_dir, simular=False, ignorar_lock=True, lock_file=lock_file
            )
            self.assertEqual(res_ignorado["removidos"], 1)
            self.assertFalse(alvo.exists())

            alvo.write_bytes(b"x" * 32)
            quatro_horas_atras = time.time() - (4 * 3600)
            os.utime(lock_file, (quatro_horas_atras, quatro_horas_atras))
            res_orfao = limpeza.limpar_temporarios_internos(
                temp_dir=temp_dir, simular=False, ignorar_lock=False, lock_file=lock_file
            )
            self.assertEqual(res_orfao["removidos"], 1)
            self.assertFalse(alvo.exists())

    def test_cli_somente_cortes_e_simular_chamam_apenas_rotinas_esperadas(self):
        with patch("limpeza.executar_limpeza") as mock_exec:
            limpeza.main(["--somente-cortes", "--simular"])
            mock_exec.assert_called_once_with(
                simular=True,
                somente_originais=False,
                somente_cortes=True,
                somente_temporarios=False,
                max_dias_kwai=7,
                ignorar_lock=False,
            )


class TestGeradorSrtResiliencia(unittest.TestCase):
    def test_encontrar_videos_pendentes_retorna_vazio_sem_erro_quando_temp_esta_sem_videos(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            temp_dir = base / "temp"
            temp_dir.mkdir()
            (temp_dir / "20261201_abc_debate.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nOi\n", encoding="utf-8")

            pendentes = gerador_srt.encontrar_videos_pendentes(base)
            self.assertEqual(pendentes, [])

    def test_encontrar_videos_pendentes_ignora_prefixos_internos(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            temp_dir = base / "temp"
            temp_dir.mkdir()
            for nome in (
                "corte_1.mp4",
                "gancho_1.mp4",
                "conteudo_1.mp4",
                "cartela_intro_1.mp4",
                "norm_1.mp4",
                "yt_upload_1.mp4",
            ):
                (temp_dir / nome).write_bytes(b"0" * 10)
            valido = temp_dir / "20261202_xyz_valido.mp4"
            valido.write_bytes(b"0" * 10)

            pendentes = gerador_srt.encontrar_videos_pendentes(base)
            self.assertEqual(pendentes, [valido])
