import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

import gerar_thumbnail_longo as gtl


class TestThumbnailLogo(unittest.TestCase):
    def test_ajustar_fonte_cabe_no_limite_e_quebra_quando_longo(self):
        im = Image.new("RGBA", (1280, 720), (10, 31, 61, 255))
        draw = ImageDraw.Draw(im)
        caminho_fonte = gtl._resolver_caminho_fonte()

        # Caso real que antes vazava à direita
        fonte, linhas = gtl.ajustar_fonte(
            draw,
            '"TOLERÂNCIA ZERO NAS RUAS"',
            caminho_fonte,
            tam_max=58,
            tam_min=40,
            largura_max=gtl.LARGURA_MAX_TEXTO,
        )
        self.assertGreaterEqual(len(linhas), 1)
        self.assertLessEqual(len(linhas), 2)
        for ln in linhas:
            larg = gtl._largura_texto(draw, ln, fonte)
            self.assertLessEqual(larg, gtl.LARGURA_MAX_TEXTO)

        # Frase muito extensa deve quebrar em 2 linhas
        fonte_l, linhas_l = gtl.ajustar_fonte(
            draw,
            "DISCUSSÃO SOBRE REGULAMENTAÇÃO DAS GRANDES PLATAFORMAS NO CONGRESSO",
            caminho_fonte,
            tam_max=58,
            tam_min=40,
            largura_max=gtl.LARGURA_MAX_TEXTO,
        )
        self.assertEqual(len(linhas_l), 2)
        for ln in linhas_l:
            self.assertLessEqual(gtl._largura_texto(draw, ln, fonte_l), gtl.LARGURA_MAX_TEXTO)

    def test_aplicar_logo_adaptativo_claro_vs_escuro(self):
        # Fundo escuro -> logo direta com sombra (sem pílula azul-marinho sólida)
        im_escuro = Image.new("RGBA", (1280, 720), (5, 10, 20, 255))
        caixa_esc = gtl.aplicar_logo(im_escuro, altura_px=64, margem=48)
        self.assertEqual(caixa_esc[0], 48)
        self.assertEqual(caixa_esc[1], 48)
        # Altura ocupada é só a logo (64px)
        self.assertEqual(caixa_esc[3] - caixa_esc[1], 64)

        # Fundo branco/claro -> aplica pílula azul-marinho com padding de 14px em cada lado (+28px)
        im_claro = Image.new("RGBA", (1280, 720), (245, 245, 245, 255))
        caixa_cla = gtl.aplicar_logo(im_claro, altura_px=64, margem=48)
        self.assertEqual(caixa_cla[0], 48)
        self.assertEqual(caixa_cla[1], 48)
        self.assertEqual(caixa_cla[3] - caixa_cla[1], 64 + 28)
        # Pixel interno da pílula (canto superior interno da margem da pílula) deve ficar escuro (azul-marinho)
        r, g, b, _ = im_claro.getpixel((56, 56))
        self.assertLess(r, 80)
        self.assertLess(g, 90)
        self.assertLess(b, 110)

    def test_gerar_thumbnail_longo_sem_selo_amarelo_e_sem_faixa_verde(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            frame = tmp / "frame_teste.jpg"
            saida = tmp / "thumb_out.jpg"
            Image.new("RGB", (1280, 720), (30, 50, 80)).save(frame)

            res = gtl.gerar_thumbnail_longo(
                video_path=None,
                timestamp_frame=0.0,
                linha_principal="DEBATE EM BRASÍLIA",
                linha_secundaria='"REGULAÇÃO DAS BIG TECHS"',
                output_thumb_path=saida,
                frame_path=frame,
            )
            self.assertTrue(res.exists())
            out_im = Image.open(res).convert("RGB")
            self.assertEqual(out_im.size, (1280, 720))

            # Nenhum pixel amarelo #FFB800 (255, 184, 0) na área onde ficava o antigo selo
            regiao_antigo_selo = out_im.crop((45, 55, 260, 110))
            amarelos = [
                px for px in regiao_antigo_selo.getdata()
                if px[0] > 230 and 150 <= px[1] <= 215 and px[2] < 40
            ]
            self.assertEqual(len(amarelos), 0)

            # Faixa lateral esquerda (x=4) não deve ser verde #0E4D2B (14, 77, 43)
            px_borda = out_im.getpixel((4, 360))
            self.assertFalse(px_borda[1] > px_borda[2] + 15)


if __name__ == "__main__":
    unittest.main()
