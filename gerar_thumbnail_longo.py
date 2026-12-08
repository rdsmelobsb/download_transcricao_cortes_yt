"""
Gerador Automático de Thumbnails 16:9 (1280x720) — Canal Política Direta.

Gera capas editoriais para vídeos longos usando a identidade visual oficial:
  - Fundo: Frame capturado do vídeo + degradê azul-profundo (#0A1F3D) na esquerda.
  - Identidade: Monograma PD (branco + ponto vermelho #C73245) no canto superior esquerdo,
    com contraste adaptativo (sombra suave em fundos escuros; pílula azul-marinho #111C30
    translúcida em fundos claros).
  - Tipografia: Auto-ajuste de tamanho e quebra em até 2 linhas para nunca vazar a tela,
    mantendo livres o terço inferior (tarjas/Libras) e o canto inferior direito (duração).
"""

import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Optional
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
LOGO_PATH = BASE_DIR / "identidade_visual" / "monograma_pd_transparente.png"

AZUL_DEGRADE = (10, 31, 61)
AZUL_MARCA = (17, 28, 48)
AMARELO_DESTAQUE = (255, 215, 0)
BRANCO = (255, 255, 255)
LARGURA_THUMB = 1280
ALTURA_THUMB = 720
MARGEM_ESQUERDA = 48
LARGURA_MAX_TEXTO = int(LARGURA_THUMB * 0.62)  # 793 px

FONTES_CANDIDATAS = (
    "C:/Windows/Fonts/seguibl.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
)


def _resolver_caminho_fonte() -> Optional[str]:
    for caminho in FONTES_CANDIDATAS:
        if Path(caminho).exists():
            return caminho
    return None


def _carregar_fonte(caminho_fonte: Optional[str], tamanho: int) -> ImageFont.ImageFont:
    if caminho_fonte:
        try:
            return ImageFont.truetype(caminho_fonte, tamanho)
        except Exception:
            pass
    return ImageFont.load_default()


def capturar_frame(video_path: Path, timestamp_segundos: float, output_image: Path) -> Path:
    """Extrai um frame estático em alta resolução usando o FFmpeg."""
    output_image.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(timestamp_segundos),
        "-i", str(video_path),
        "-vframes", "1",
        "-q:v", "2",
        str(output_image),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return output_image


@lru_cache(maxsize=8)
def _carregar_logo(altura_px: int, logo_path_str: str = str(LOGO_PATH)) -> Image.Image:
    """Carrega o monograma PD, recorta a área útil (getbbox) e redimensiona com LANCZOS."""
    logo = Image.open(logo_path_str).convert("RGBA")
    bbox = logo.getbbox()
    if bbox:
        logo = logo.crop(bbox)
    proporcao = altura_px / float(logo.height)
    largura_px = max(1, int(round(logo.width * proporcao)))
    return logo.resize((largura_px, altura_px), Image.Resampling.LANCZOS)


def _luminancia_media(im: Image.Image, caixa: tuple[int, int, int, int]) -> float:
    """Calcula a luminância relativa média (0.0 a 1.0) de uma região da imagem."""
    x0, y0, x1, y1 = caixa
    x0 = max(0, min(im.width - 1, x0))
    y0 = max(0, min(im.height - 1, y0))
    x1 = max(x0 + 1, min(im.width, x1))
    y1 = max(y0 + 1, min(im.height, y1))
    recorte = im.crop((x0, y0, x1, y1)).convert("RGB")
    pixels = list(recorte.getdata())
    if not pixels:
        return 0.0
    soma = sum(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in pixels)
    return soma / (len(pixels) * 255.0)


def _criar_sombra_logo(logo: Image.Image, raio: int = 6, alpha_max: int = 90) -> Image.Image:
    """Gera uma sombra suave baseada no canal alfa da logo."""
    pad = raio * 2
    largura = logo.width + pad * 2
    altura = logo.height + pad * 2
    alfa = logo.getchannel("A").point(lambda p: int(p * (alpha_max / 255.0)))
    sombra = Image.new("RGBA", (largura, altura), (0, 0, 0, 0))
    silhueta = Image.new("RGBA", logo.size, (0, 0, 0, 255))
    silhueta.putalpha(alfa)
    sombra.paste(silhueta, (pad, pad))
    return sombra.filter(ImageFilter.GaussianBlur(radius=raio))


def aplicar_logo(
    im: Image.Image,
    altura_px: int = 64,
    margem: int = MARGEM_ESQUERDA,
    limiar_claro: float = 0.45,
    logo_path: Path = LOGO_PATH,
) -> tuple[int, int, int, int]:
    """
    Aplica o monograma PD no canto superior esquerdo com contraste adaptativo.
    - Fundo escuro (< limiar_claro): logo direta com sombra suave.
    - Fundo claro (>= limiar_claro): pílula azul-marinho translúcida (#111C30, alpha 210).
    Retorna a caixa (x0, y0, x1, y1) efetivamente ocupada.
    """
    if not logo_path.exists():
        return (margem, margem, margem, margem)

    logo = _carregar_logo(altura_px, str(logo_path))
    pad_pilula = 14
    caixa_amostra = (
        margem,
        margem,
        margem + logo.width + pad_pilula * 2,
        margem + logo.height + pad_pilula * 2,
    )
    lum = _luminancia_media(im, caixa_amostra)

    if lum >= limiar_claro:
        x0, y0 = margem, margem
        x1 = x0 + logo.width + pad_pilula * 2
        y1 = y0 + logo.height + pad_pilula * 2
        camada_pilula = Image.new("RGBA", im.size, (0, 0, 0, 0))
        draw_p = ImageDraw.Draw(camada_pilula)
        draw_p.rounded_rectangle(
            [x0, y0, x1, y1],
            radius=18,
            fill=(*AZUL_MARCA, 210),
        )
        im.alpha_composite(camada_pilula)
        im.alpha_composite(logo, (x0 + pad_pilula, y0 + pad_pilula))
        return (x0, y0, x1, y1)

    x_logo, y_logo = margem, margem
    raio = 6
    sombra = _criar_sombra_logo(logo, raio=raio, alpha_max=90)
    im.alpha_composite(sombra, (x_logo - raio * 2, y_logo - raio * 2 + 2))
    im.alpha_composite(logo, (x_logo, y_logo))
    return (x_logo, y_logo, x_logo + logo.width, y_logo + logo.height)


def _largura_texto(draw: ImageDraw.ImageDraw, texto: str, fonte: ImageFont.ImageFont, stroke_width: int = 3) -> int:
    bbox = draw.textbbox((0, 0), texto, font=fonte, stroke_width=stroke_width)
    return int(bbox[2] - bbox[0])


def _quebrar_duas_linhas(texto: str) -> list[str]:
    palavras = texto.split()
    if len(palavras) <= 1:
        return [texto]
    meio = len(texto) / 2.0
    melhor_idx = 1
    melhor_diff = float("inf")
    acum = 0
    for idx in range(1, len(palavras)):
        acum += len(palavras[idx - 1]) + (1 if idx > 1 else 0)
        diff = abs(acum - meio)
        if diff < melhor_diff:
            melhor_diff = diff
            melhor_idx = idx
    return [" ".join(palavras[:melhor_idx]), " ".join(palavras[melhor_idx:])]


def ajustar_fonte(
    draw: ImageDraw.ImageDraw,
    texto: str,
    caminho_fonte: Optional[str],
    tam_max: int,
    tam_min: int,
    largura_max: int,
    stroke_width: int = 3,
) -> tuple[ImageFont.ImageFont, list[str]]:
    """
    Reduz a fonte de 2 em 2 px até o texto caber em uma linha dentro de `largura_max`.
    Se não couber nem em `tam_min`, quebra em até 2 linhas e reajusta se necessário.
    """
    texto_limpo = " ".join((texto or "").strip().split()).upper()
    if not texto_limpo:
        return _carregar_fonte(caminho_fonte, tam_max), []

    for tam in range(tam_max, tam_min - 1, -2):
        fonte = _carregar_fonte(caminho_fonte, tam)
        if _largura_texto(draw, texto_limpo, fonte, stroke_width=stroke_width) <= largura_max:
            return fonte, [texto_limpo]

    linhas = _quebrar_duas_linhas(texto_limpo)
    for tam in range(tam_min, 24, -2):
        fonte = _carregar_fonte(caminho_fonte, tam)
        if all(_largura_texto(draw, ln, fonte, stroke_width=stroke_width) <= largura_max for ln in linhas):
            return fonte, linhas

    return _carregar_fonte(caminho_fonte, 24), linhas


def gerar_thumbnail_longo(
    video_path: Optional[Path],
    timestamp_frame: float,
    linha_principal: str,
    linha_secundaria: str,
    output_thumb_path: Path,
    frame_path: Optional[Path] = None,
    logo_path: Path = LOGO_PATH,
) -> Path:
    """Monta a imagem final em 1280x720 pronta para upload na API do YouTube."""
    frame_temp: Optional[Path] = None
    if frame_path is not None:
        origem_frame = Path(frame_path)
    else:
        if video_path is None:
            raise ValueError("Informe video_path ou frame_path para gerar a thumbnail.")
        frame_temp = TEMP_DIR / f"frame_{output_thumb_path.stem}.jpg"
        origem_frame = capturar_frame(video_path, timestamp_frame, frame_temp)

    try:
        im = Image.open(origem_frame).convert("RGBA")
        im = im.resize((LARGURA_THUMB, ALTURA_THUMB), Image.Resampling.LANCZOS)

        # Contraste e saturação equilibrados para destaque no feed
        im = ImageEnhance.Contrast(im).enhance(1.20)
        im = ImageEnhance.Color(im).enhance(1.22)

        # Degradê azul-profundo no lado esquerdo para garantir leitura do texto e da logo
        overlay = Image.new("RGBA", (LARGURA_THUMB, ALTURA_THUMB), (0, 0, 0, 0))
        draw_overlay = ImageDraw.Draw(overlay)
        for x in range(820):
            alpha = int(235 * max(0.0, 1.0 - (x / 820.0)) ** 1.15)
            draw_overlay.line([(x, 0), (x, ALTURA_THUMB)], fill=(*AZUL_DEGRADE, alpha))
        im = Image.alpha_composite(im, overlay)

        # 1. Monograma PD no canto superior esquerdo (contraste adaptativo)
        caixa_logo = aplicar_logo(
            im,
            altura_px=64,
            margem=MARGEM_ESQUERDA,
            limiar_claro=0.45,
            logo_path=logo_path,
        )

        # 2. Tipografia com auto-ajuste e contorno limpo
        draw = ImageDraw.Draw(im)
        caminho_fonte = _resolver_caminho_fonte()
        stroke_w = 3
        stroke_fill = (0, 0, 0, 210)

        fonte_p1, linhas_p1 = ajustar_fonte(
            draw, linha_principal, caminho_fonte,
            tam_max=64, tam_min=44, largura_max=LARGURA_MAX_TEXTO, stroke_width=stroke_w,
        )
        fonte_p2, linhas_p2 = ajustar_fonte(
            draw, linha_secundaria, caminho_fonte,
            tam_max=58, tam_min=40, largura_max=LARGURA_MAX_TEXTO, stroke_width=stroke_w,
        )

        y_cursor = caixa_logo[3] + 40
        for ln in linhas_p1:
            draw.text(
                (MARGEM_ESQUERDA, y_cursor),
                ln,
                fill=BRANCO,
                font=fonte_p1,
                stroke_width=stroke_w,
                stroke_fill=stroke_fill,
            )
            bbox = draw.textbbox((MARGEM_ESQUERDA, y_cursor), ln, font=fonte_p1, stroke_width=stroke_w)
            y_cursor = int(bbox[3]) + 14

        y_cursor += 8
        for ln in linhas_p2:
            draw.text(
                (MARGEM_ESQUERDA, y_cursor),
                ln,
                fill=AMARELO_DESTAQUE,
                font=fonte_p2,
                stroke_width=stroke_w,
                stroke_fill=stroke_fill,
            )
            bbox = draw.textbbox((MARGEM_ESQUERDA, y_cursor), ln, font=fonte_p2, stroke_width=stroke_w)
            y_cursor = int(bbox[3]) + 12

        output_thumb_path.parent.mkdir(parents=True, exist_ok=True)
        im.convert("RGB").save(str(output_thumb_path), quality=95)
    finally:
        if frame_temp is not None and frame_temp.exists():
            frame_temp.unlink()

    print(f"🖼️ Thumbnail gerada com sucesso: {output_thumb_path}")
    return output_thumb_path


if __name__ == "__main__":
    v_origem = TEMP_DIR / "20261128_sew72BcHwYA_Exercito_do_Lula_com_a_Juventude.mp4"
    if v_origem.exists():
        thumb_saida = OUTPUT_DIR / "thumb_longo_sew72BcHwYA.jpg"
        gerar_thumbnail_longo(
            video_path=v_origem,
            timestamp_frame=4360.0,
            linha_principal="LULA REVELA:",
            linha_secundaria="'ENTRAMOS DE SAPATO ALTO!'",
            output_thumb_path=thumb_saida,
        )
