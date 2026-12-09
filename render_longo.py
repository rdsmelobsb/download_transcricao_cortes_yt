"""
Renderizador de Vídeos Longos (16:9 Horizontal) — Canal Política Direta.

Monta vídeos longos com padrão profissional:
  1. Gancho forte de impacto nos primeiros 10 a 15 segundos.
  2. Narração neural (edge-tts pt-BR-AntonioNeural) de abertura com contexto jornalístico.
  3. Vinheta de abertura de 4s (se existir em assets/vinheta/abertura_16x9.mp4).
  4. Bloco central de conteúdo em 16:9 1080p nativo com áudio balanceado.
  5. Encerramento com CTA de inscrição e debate nos comentários.
  6. Vinheta final (se existir em assets/vinheta/encerramento_16x9.mp4).
"""

import argparse
import asyncio
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

import edge_tts

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
ASSETS_DIR = BASE_DIR / "assets" / "vinheta"

VOZ_PADRAO = "pt-BR-AntonioNeural"


async def sintetizar_audio(texto: str, arquivo_saida: Path, voz: str = VOZ_PADRAO) -> Path:
    """Gera áudio narrado usando voz neural natural."""
    arquivo_saida.parent.mkdir(parents=True, exist_ok=True)
    comunicador = edge_tts.Communicate(texto, voz)
    await comunicador.save(str(arquivo_saida))
    return arquivo_saida


def criar_cartela_abertura(
    audio_path: Path,
    titulo_linha1: str,
    titulo_linha2: str,
    output_video_path: Path,
    duracao_segundos: float,
) -> Path:
    """
    Gera um clipe de abertura em 1080p (1920x1080) com fundo oficial azul-profundo (#0A1F3D),
    tipografia sans-serif extra-bold branca/ouro e o áudio da narração, usando Pillow para render impecável.
    """
    from PIL import Image, ImageDraw, ImageFont

    output_video_path.parent.mkdir(parents=True, exist_ok=True)
    img_cartela = TEMP_DIR / f"frame_{output_video_path.stem}.png"

    im = Image.new("RGB", (1920, 1080), "#0A1F3D")
    draw = ImageDraw.Draw(im)
    draw.rectangle([0, 980, 1920, 990], fill="#FFB800")

    fonte_caminho = "C:/Windows/Fonts/arialbd.ttf"
    fonte_regular = "C:/Windows/Fonts/arial.ttf"
    try:
        font_marca = ImageFont.truetype(fonte_caminho, 36)
        font_l1 = ImageFont.truetype(fonte_caminho, 54)
        font_l2 = ImageFont.truetype(fonte_regular, 46)
    except Exception:
        font_marca = font_l1 = font_l2 = ImageFont.load_default()

    w_m = draw.textlength("POLÍTICA DIRETA", font=font_marca)
    draw.text(((1920 - w_m)/2, 380), "POLÍTICA DIRETA", fill="#FFB800", font=font_marca)

    w_1 = draw.textlength(titulo_linha1, font=font_l1)
    draw.text(((1920 - w_1)/2, 470), titulo_linha1, fill="white", font=font_l1)

    w_2 = draw.textlength(titulo_linha2, font=font_l2)
    draw.text(((1920 - w_2)/2, 560), titulo_linha2, fill="white", font=font_l2)

    im.save(str(img_cartela))

    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(img_cartela),
        "-i", str(audio_path),
        "-r", "30",
        "-c:v", "libx264", "-tune", "stillimage", "-preset", "fast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-t", str(duracao_segundos),
        str(output_video_path),
    ]

    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if img_cartela.exists():
        img_cartela.unlink()
    return output_video_path


def cortar_trecho_video(
    video_origem: Path,
    inicio_seg: float,
    fim_seg: float,
    output_path: Path,
) -> Path:
    """Recorta o bloco central em 16:9 normalizando para 1080p 30fps 48kHz stereo."""
    duracao = fim_seg - inicio_seg
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(inicio_seg),
        "-i", str(video_origem),
        "-t", str(duracao),
        "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:black,fps=30",
        "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        str(output_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return output_path


def normalizar_vinheta_16x9(vinheta_origem: Path) -> Path:
    """Normaliza uma vinheta (ex: 720p 24fps) para 1920x1080 30fps 48kHz stereo com cache em temp/."""
    cache_path = TEMP_DIR / f"norm_{vinheta_origem.name}"
    if cache_path.exists() and cache_path.stat().st_mtime >= vinheta_origem.stat().st_mtime:
        return cache_path

    cmd = [
        "ffmpeg", "-y",
        "-i", str(vinheta_origem),
        "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:black,fps=30",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        str(cache_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return cache_path


def concatenar_videos(lista_videos: list[Path], video_final: Path) -> Path:
    """Concatena uma lista de arquivos de vídeo em um arquivo final unificado."""
    txt_concat = TEMP_DIR / "lista_concat_longo.txt"
    try:
        with open(txt_concat, "w", encoding="utf-8") as f:
            for v in lista_videos:
                f.write(f"file '{v.resolve().as_posix()}'\n")

        cmd = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(txt_concat),
            "-c:v", "libx264", "-preset", "fast", "-crf", "20",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(video_final),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    finally:
        try:
            txt_concat.unlink(missing_ok=True)
        except OSError:
            pass
    return video_final


def medir_duracao_segundos(caminho: Path) -> float:
    """Mede a duração exata de um arquivo de mídia em segundos via ffprobe."""
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(caminho),
            ],
            text=True,
        ).strip()
        return float(out)
    except Exception:
        return 0.0


def renderizar_video_longo_com_metadados(
    video_fonte: Path,
    inicio_seg: float,
    fim_seg: float,
    nome_identificador: str,
    texto_narracao_intro: str,
    titulo_cartela_l1: str,
    titulo_cartela_l2: str,
    incluir_gancho: bool = True,
    segundos_gancho: float = 12.0,
    gancho_inicio_seg: Optional[float] = None,
    gancho_fim_seg: Optional[float] = None,
) -> dict[str, Any]:
    """
    Renderiza um vídeo longo completo de 8 a 15 minutos seguindo a estrutura jornalística
    sem repetir a abertura após a vinheta, e retorna:
    {'video_path': Path, 'offset_conteudo_seg': float, 'duracao_total_seg': float, 'inicio_conteudo_efetivo_seg': float}.
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    TEMP_DIR.mkdir(parents=True, exist_ok=True)

    partes_abertura: list[Path] = []
    partes_para_concatenar: list[Path] = []
    temporarios_execucao: list[Path] = []
    inicio_conteudo_efetivo = float(inicio_seg)

    try:
        # 1. Gancho inicial (se ativado) — nunca duplica os primeiros segundos no bloco principal
        if incluir_gancho:
            gancho_path = TEMP_DIR / f"gancho_{nome_identificador}.mp4"
            temporarios_execucao.append(gancho_path)
            tem_teaser_distinto = (
                gancho_inicio_seg is not None
                and gancho_fim_seg is not None
                and gancho_fim_seg > gancho_inicio_seg
                and gancho_inicio_seg >= (inicio_seg + 20.0)
                and gancho_fim_seg <= fim_seg
            )
            if tem_teaser_distinto:
                g_ini = float(gancho_inicio_seg)  # type: ignore[arg-type]
                g_fim = float(gancho_fim_seg)     # type: ignore[arg-type]
                print(f"🎬 [1/4] Extraindo gancho teaser do miolo ({g_fim - g_ini:.1f}s em {g_ini:.1f}s)...")
            else:
                g_ini = float(inicio_seg)
                g_fim = min(float(inicio_seg) + float(segundos_gancho), float(fim_seg) - 1.0)
                inicio_conteudo_efetivo = g_fim
                print(f"🎬 [1/4] Extraindo gancho inicial ({g_fim - g_ini:.1f}s; bloco principal segue de {inicio_conteudo_efetivo:.1f}s)...")

            cortar_trecho_video(video_fonte, g_ini, g_fim, gancho_path)
            partes_abertura.append(gancho_path)
            partes_para_concatenar.append(gancho_path)

        # 2. Narração de abertura com cartela editorial
        print("🎙️ [2/4] Sintetizando narração neural e cartela...")
        audio_intro = TEMP_DIR / f"intro_{nome_identificador}.mp3"
        temporarios_execucao.append(audio_intro)
        asyncio.run(sintetizar_audio(texto_narracao_intro, audio_intro))

        dur_audio = medir_duracao_segundos(audio_intro) + 0.5

        video_intro = TEMP_DIR / f"cartela_intro_{nome_identificador}.mp4"
        temporarios_execucao.append(video_intro)
        criar_cartela_abertura(audio_intro, titulo_cartela_l1, titulo_cartela_l2, video_intro, dur_audio)
        partes_abertura.append(video_intro)
        partes_para_concatenar.append(video_intro)

        # 3. Vinheta de Abertura (se existir em assets/vinheta/abertura_16x9.mp4)
        vinheta_abertura = ASSETS_DIR / "abertura_16x9.mp4"
        if vinheta_abertura.exists():
            print("✨ Vinheta de abertura detectada! Normalizando e adicionando à montagem...")
            vinheta_norm = normalizar_vinheta_16x9(vinheta_abertura)
            partes_abertura.append(vinheta_norm)
            partes_para_concatenar.append(vinheta_norm)

        offset_conteudo_seg = round(sum(medir_duracao_segundos(p) for p in partes_abertura), 2)

        # 4. Bloco principal de conteúdo
        print(f"📹 [3/4] Extraindo bloco principal ({int((fim_seg - inicio_conteudo_efetivo)/60)} minutos)...")
        bloco_principal = TEMP_DIR / f"conteudo_{nome_identificador}.mp4"
        temporarios_execucao.append(bloco_principal)
        cortar_trecho_video(video_fonte, inicio_conteudo_efetivo, fim_seg, bloco_principal)
        partes_para_concatenar.append(bloco_principal)

        # 5. Vinheta de Encerramento (se existir)
        vinheta_encerramento = ASSETS_DIR / "encerramento_16x9.mp4"
        if vinheta_encerramento.exists():
            print("✨ Vinheta de encerramento detectada! Normalizando e adicionando à montagem...")
            partes_para_concatenar.append(normalizar_vinheta_16x9(vinheta_encerramento))

        # Concatenação final
        video_saida = OUTPUT_DIR / f"longo_{nome_identificador}.mp4"
        print(f"🚀 [4/4] Renderizando vídeo longo final: {video_saida.name}...")
        concatenar_videos(partes_para_concatenar, video_saida)

        duracao_total_seg = round(medir_duracao_segundos(video_saida), 2)
        print(f"✅ Vídeo longo concluído com sucesso: {video_saida}")
        return {
            "video_path": video_saida,
            "offset_conteudo_seg": offset_conteudo_seg,
            "duracao_total_seg": duracao_total_seg,
            "inicio_conteudo_efetivo_seg": round(inicio_conteudo_efetivo, 3),
        }
    finally:
        for tmp in temporarios_execucao:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def renderizar_video_longo(
    video_fonte: Path,
    inicio_seg: float,
    fim_seg: float,
    nome_identificador: str,
    texto_narracao_intro: str,
    titulo_cartela_l1: str,
    titulo_cartela_l2: str,
    incluir_gancho: bool = True,
    segundos_gancho: float = 12.0,
    gancho_inicio_seg: Optional[float] = None,
    gancho_fim_seg: Optional[float] = None,
) -> Path:
    """Wrapper retrocompatível que retorna apenas o Path do vídeo renderizado."""
    res = renderizar_video_longo_com_metadados(
        video_fonte=video_fonte,
        inicio_seg=inicio_seg,
        fim_seg=fim_seg,
        nome_identificador=nome_identificador,
        texto_narracao_intro=texto_narracao_intro,
        titulo_cartela_l1=titulo_cartela_l1,
        titulo_cartela_l2=titulo_cartela_l2,
        incluir_gancho=incluir_gancho,
        segundos_gancho=segundos_gancho,
        gancho_inicio_seg=gancho_inicio_seg,
        gancho_fim_seg=gancho_fim_seg,
    )
    return res["video_path"]


if __name__ == "__main__":
    # Teste de execução direta
    v_origem = TEMP_DIR / "20261128_sew72BcHwYA_Exercito_do_Lula_com_a_Juventude.mp4"
    if v_origem.exists():
        renderizar_video_longo(
            video_fonte=v_origem,
            inicio_seg=4340.0,   # 01:12:20
            fim_seg=4980.0,      # 01:23:00 (~10min40s)
            nome_identificador="sew72BcHwYA_lula_juventude",
            texto_narracao_intro="Olá, você está no Política Direta. Em encontro transmitido ao vivo, o presidente Lula debate com André Janones e lideranças da juventude sobre o futuro político do Brasil e a mobilização nacional.",
            titulo_cartela_l1="ENCONTRO COM A JUVENTUDE",
            titulo_cartela_l2="Lula e André Janones debatem o futuro do Brasil",
        )
