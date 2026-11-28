"""
Gerador Automático de Thumbnails 16:9 (1280x720) — Canal Política Direta.

Gera capas magnéticas para vídeos longos usando a paleta oficial:
  - Fundo: Frame capturado do momento mais expressivo do vídeo + overlay degradê azul-profundo (#0A1F3D).
  - Título: 2 a 3 linhas com tipografia extra-bold de alto impacto visual (Branco + Amarelo #FFB800).
  - Selo Oficial: Barra lateral ou superior com a marca d'água POLÍTICA DIRETA.
"""

import subprocess
from pathlib import Path
from typing import Optional
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"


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


def gerar_thumbnail_longo(
    video_path: Path,
    timestamp_frame: float,
    selo_destaque: str,      # Ex: "AO VIVO COM JANONES"
    linha_principal: str,    # Ex: "LULA DISPARA:"
    linha_secundaria: str,   # Ex: "'ERRAMOS NO 1º TURNO!'"
    output_thumb_path: Path,
) -> Path:
    """Monta a imagem final em 1280x720 pronta para upload na API do YouTube."""
    frame_temp = TEMP_DIR / f"frame_{output_thumb_path.stem}.jpg"
    capturar_frame(video_path, timestamp_frame, frame_temp)

    # Abrir e redimensionar para 1280x720
    im = Image.open(frame_temp).convert("RGBA")
    im = im.resize((1280, 720), Image.Resampling.LANCZOS)

    # Aumentar contraste e saturação para visual chamativo no feed
    im = ImageEnhance.Contrast(im).enhance(1.25)
    im = ImageEnhance.Color(im).enhance(1.3)

    # Criar camada de overlay escuro gradiente na esquerda para o texto
    overlay = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    draw_overlay = ImageDraw.Draw(overlay)

    # Gradiente escuro no lado esquerdo
    for x in range(1280):
        # Opacidade decrescente da esquerda para a direita
        alpha = int(240 * max(0.0, 1.0 - (x / 750.0)))
        draw_overlay.line([(x, 0), (x, 720)], fill=(10, 31, 61, alpha))

    im = Image.alpha_composite(im, overlay)
    draw = ImageDraw.Draw(im)

    # Fontes do Windows
    fonte_caminho = "C:/Windows/Fonts/arialbd.ttf"
    try:
        font_selo = ImageFont.truetype(fonte_caminho, 30)
        font_p1 = ImageFont.truetype(fonte_caminho, 64)
        font_p2 = ImageFont.truetype(fonte_caminho, 58)
    except Exception:
        font_selo = font_p1 = font_p2 = ImageFont.load_default()

    # 1. Selo em Amarelo (#FFB800)
    draw.rectangle([50, 60, 50 + len(selo_destaque)*18, 105], fill=(255, 184, 0, 255))
    draw.text((65, 65), selo_destaque.upper(), fill=(10, 31, 61), font=font_selo)

    # 2. Linha Principal em Branco com sombra preta
    draw.text((54, 184), linha_principal.upper(), fill=(0, 0, 0), font=font_p1)
    draw.text((50, 180), linha_principal.upper(), fill=(255, 255, 255), font=font_p1)

    # 3. Linha Secundária em Amarelo Ouro com sombra
    draw.text((54, 274), linha_secundaria.upper(), fill=(0, 0, 0), font=font_p2)
    draw.text((50, 270), linha_secundaria.upper(), fill=(255, 215, 0), font=font_p2)

    # Barra lateral verde-escuro (#0E4D2B)
    draw.rectangle([0, 0, 16, 720], fill=(14, 77, 43))

    # Salvar em JPEG final
    output_thumb_path.parent.mkdir(parents=True, exist_ok=True)
    im.convert("RGB").save(str(output_thumb_path), quality=95)

    if frame_temp.exists():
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
            selo_destaque="EXCLUSIVO • AO VIVO",
            linha_principal="LULA REVELA:",
            linha_secundaria="'ENTRAMOS DE SAPATO ALTO!'",
            output_thumb_path=thumb_saida,
        )
