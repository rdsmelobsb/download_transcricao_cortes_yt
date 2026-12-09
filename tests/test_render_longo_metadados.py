import unittest
from pathlib import Path
from unittest.mock import patch

import render_longo


class TestRenderLongoMetadados(unittest.TestCase):
    def test_renderizar_video_longo_com_metadados_calcula_offset_exato(self):
        duracoes = {
            "gancho_teste123.mp4": 12.0,
            "intro_teste123.mp3": 10.0,
            "cartela_intro_teste123.mp4": 10.5,
            "norm_abertura_16x9.mp4": 4.03,
            "longo_teste123.mp4": 526.53,
        }

        def fake_medir(caminho: Path) -> float:
            return duracoes.get(Path(caminho).name, 0.0)

        with patch.object(render_longo, "cortar_trecho_video", side_effect=lambda src, i, f, out: out), \
             patch.object(render_longo, "sintetizar_audio", return_value=None), \
             patch.object(render_longo.asyncio, "run", return_value=None), \
             patch.object(render_longo, "criar_cartela_abertura", side_effect=lambda a, l1, l2, out, d: out), \
             patch.object(render_longo, "normalizar_vinheta_16x9", side_effect=lambda p: render_longo.TEMP_DIR / f"norm_{p.name}"), \
             patch.object(render_longo, "concatenar_videos", side_effect=lambda partes, out: out), \
             patch.object(render_longo, "medir_duracao_segundos", side_effect=fake_medir):
            res = render_longo.renderizar_video_longo_com_metadados(
                video_fonte=Path("temp/fake.mp4"),
                inicio_seg=100.0,
                fim_seg=600.0,
                nome_identificador="teste123",
                texto_narracao_intro="Texto de abertura.",
                titulo_cartela_l1="TITULO",
                titulo_cartela_l2="Subtitulo",
            )

        self.assertEqual(res["video_path"].name, "longo_teste123.mp4")
        self.assertAlmostEqual(res["offset_conteudo_seg"], 26.53, places=2)
        self.assertAlmostEqual(res["duracao_total_seg"], 526.53, places=2)
        self.assertAlmostEqual(res["inicio_conteudo_efetivo_seg"], 112.0, places=2)

    def test_render_longo_nao_repete_abertura_com_e_sem_teaser_do_miolo(self):
        chamadas_corte: list[tuple[float, float, str]] = []

        def fake_cortar(src, i, f, out):
            chamadas_corte.append((i, f, Path(out).name))
            return out

        with patch.object(render_longo, "cortar_trecho_video", side_effect=fake_cortar), \
             patch.object(render_longo, "sintetizar_audio", return_value=None), \
             patch.object(render_longo.asyncio, "run", return_value=None), \
             patch.object(render_longo, "criar_cartela_abertura", side_effect=lambda a, l1, l2, out, d: out), \
             patch.object(render_longo, "normalizar_vinheta_16x9", side_effect=lambda p: render_longo.TEMP_DIR / f"norm_{p.name}"), \
             patch.object(render_longo, "concatenar_videos", side_effect=lambda partes, out: out), \
             patch.object(render_longo, "medir_duracao_segundos", return_value=10.0):
            # Modo 1: sem teaser distinto -> bloco principal começa em 100 + 12 = 112
            chamadas_corte.clear()
            res1 = render_longo.renderizar_video_longo_com_metadados(
                video_fonte=Path("temp/fake.mp4"),
                inicio_seg=100.0,
                fim_seg=600.0,
                nome_identificador="sem_teaser",
                texto_narracao_intro="Texto.",
                titulo_cartela_l1="TITULO",
                titulo_cartela_l2="Sub",
            )
            self.assertEqual(chamadas_corte[0][:2], (100.0, 112.0))
            self.assertEqual(chamadas_corte[1][:2], (112.0, 600.0))
            self.assertEqual(res1["inicio_conteudo_efetivo_seg"], 112.0)

            # Modo 2: com teaser do miolo -> gancho usa [250, 260] e bloco principal começa em 100
            chamadas_corte.clear()
            res2 = render_longo.renderizar_video_longo_com_metadados(
                video_fonte=Path("temp/fake.mp4"),
                inicio_seg=100.0,
                fim_seg=600.0,
                nome_identificador="com_teaser",
                texto_narracao_intro="Texto.",
                titulo_cartela_l1="TITULO",
                titulo_cartela_l2="Sub",
                gancho_inicio_seg=250.0,
                gancho_fim_seg=260.0,
            )
            self.assertEqual(chamadas_corte[0][:2], (250.0, 260.0))
            self.assertEqual(chamadas_corte[1][:2], (100.0, 600.0))
            self.assertEqual(res2["inicio_conteudo_efetivo_seg"], 100.0)

    def test_renderizar_video_longo_retrocompativel_retorna_path(self):
        with patch.object(
            render_longo,
            "renderizar_video_longo_com_metadados",
            return_value={
                "video_path": Path("cortes_prontos/longo_teste123.mp4"),
                "offset_conteudo_seg": 26.53,
                "duracao_total_seg": 526.53,
            },
        ):
            out = render_longo.renderizar_video_longo(
                video_fonte=Path("temp/fake.mp4"),
                inicio_seg=100.0,
                fim_seg=600.0,
                nome_identificador="teste123",
                texto_narracao_intro="Texto",
                titulo_cartela_l1="TITULO",
                titulo_cartela_l2="Subtitulo",
            )
        self.assertIsInstance(out, Path)
        self.assertEqual(out.name, "longo_teste123.mp4")


if __name__ == "__main__":
    unittest.main()
