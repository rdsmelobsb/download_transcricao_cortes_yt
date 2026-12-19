import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import ffmpeg

import manifesto

# =====================================================================
# 1. CONFIGURAÇÃO DE DIRETÓRIOS
# =====================================================================

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
FILA_EDICAO_DIR = TEMP_DIR / "fila_edicao"
CORTES_EDITADOS_DIR = TEMP_DIR / "cortes_editados"
MODO_BRUTO_16X9 = "bruto16x9"

SUFIXOS_MODO = {
    "1": "vertical_intermed",
    "2": "original",
    "3": "com_blur",
    "4": "vertical_com_blur",
    "5": "vertical_tela_cheia",
    MODO_BRUTO_16X9: "raw16x9",
}

_PADRAO_TIMESTAMP_SRT = re.compile(
    r"(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})"
)


def localizar_video(video_path_str: str) -> Path:
    """
    Procura o arquivo de vídeo automaticamente:
    1. No caminho exato informado
    2. Dentro da pasta 'temp/'
    3. Na pasta raiz do projeto
    4. Por correspondência parcial (ex.: ID do vídeo) dentro de 'temp/'
    """
    caminho_informado = Path(video_path_str)
    nome_arquivo = caminho_informado.name

    candidatos = [
        caminho_informado,
        TEMP_DIR / nome_arquivo,
        BASE_DIR / caminho_informado,
        BASE_DIR / nome_arquivo,
    ]

    for candidato in candidatos:
        if candidato.exists() and candidato.is_file():
            return candidato.resolve()

    # Busca flexível em temp/ caso tenha sido informado apenas parte do nome ou ID
    if TEMP_DIR.exists():
        correspondencias = [
            p for p in TEMP_DIR.iterdir()
            if p.is_file()
            and not p.name.lower().startswith("corte_")
            and p.suffix.lower() in {".mp4", ".mkv", ".mov", ".webm"}
            and video_path_str.lower() in p.name.lower()
        ]
        if len(correspondencias) == 1:
            return correspondencias[0].resolve()

    return (TEMP_DIR / nome_arquivo).resolve()


# =====================================================================
# 2. FUNÇÃO PARA PERGUNTAR O FORMATO AO USUÁRIO
# =====================================================================

def perguntar_modo_de_corte() -> str:
    print("===================================================")
    print("          ESCOLHA O MODO DE CORTE DO VÍDEO         ")
    print("===================================================")
    print("[1] Vertical intermediário (9:16 com respiro/faixas)")
    print("[2] Formato original (Apenas início e fim)")
    print("[3] Remover/Borrar marca d'água (delogo)")
    print("[4] Vertical intermediário + Borrar marca d'água")
    print("[5] Vertical TELA CHEIA (9:16 Puro sem faixas pretas)")
    print(f"[{MODO_BRUTO_16X9}] Bruto 16:9 tela cheia + SRT recortado (fila reelv3)")
    print("===================================================")

    while True:
        escolha = input(
            f"Digite a opção desejada (1 a 5 ou {MODO_BRUTO_16X9}): "
        ).strip()
        if escolha in SUFIXOS_MODO:
            return escolha
        print(f"⚠️ Opção inválida! Digite 1 a 5 ou {MODO_BRUTO_16X9}.\n")


# =====================================================================
# 3. SELEÇÃO DAS TAREFAS A RENDERIZAR (LIDAS DO MANIFESTO)
# =====================================================================

def selecionar_tarefas(
    tarefas: list[dict],
    ids: list[str] | None,
    todos: bool,
) -> list[dict]:
    """
    Por padrão renderiza apenas os cortes 'pendente' (excluindo tipo 'longo').
    --id  : renderiza os ids informados (qualquer status, exceto inexistentes).
    --todos: renderiza todos os cortes não publicados (excluindo tipo 'longo').
    """
    if ids:
        por_id = {t["id"]: t for t in tarefas}
        inexistentes = [i for i in ids if i not in por_id]
        if inexistentes:
            print(f"⚠️ Ids não encontrados no manifesto: {', '.join(inexistentes)}")
        return [por_id[i] for i in ids if i in por_id]

    if todos:
        return [
            t
            for t in tarefas
            if t.get("status") != manifesto.STATUS_PUBLICADO
            and t.get("tipo") != "longo"
        ]

    return [
        t
        for t in tarefas
        if t.get("status") == manifesto.STATUS_PENDENTE
        and t.get("tipo") != "longo"
    ]


# =====================================================================
# 4. HELPERS PARA MODO BRUTO 16:9 + SRT RECORTADO
# =====================================================================

BRUTO_16X9_ALVO_MB = 8.5
BRUTO_16X9_LIMITE_MB = 9.5
BRUTO_16X9_ALVO_BYTES = int(BRUTO_16X9_ALVO_MB * 1024 * 1024)
BRUTO_16X9_LIMITE_BYTES = int(BRUTO_16X9_LIMITE_MB * 1024 * 1024)
BRUTO_16X9_VBITRATE_MIN_KBPS = 350
BRUTO_16X9_VBITRATE_MAX_KBPS = 1100
BRUTO_16X9_VBITRATE_FALLBACK_MIN_KBPS = 150
BRUTO_16X9_AUDIO_OVERHEAD_KBPS = 110
_REPLACE_TENTATIVAS = 6
_REPLACE_ESPERA_INICIAL = 0.2
_REPLACE_ESPERA_MAXIMA = 1.0


def calcular_bitrate_video_bruto_16x9(duracao_s: float) -> int:
    """Calcula o bitrate de vídeo (kbps) para mirar ~8,5 MB sem estourar 9,5 MB."""
    return min(
        BRUTO_16X9_VBITRATE_MAX_KBPS,
        max(
            BRUTO_16X9_VBITRATE_MIN_KBPS,
            int((BRUTO_16X9_ALVO_MB * 8192) / max(duracao_s, 1) - BRUTO_16X9_AUDIO_OVERHEAD_KBPS),
        ),
    )


def _calcular_bitrate_fallback_bruto_16x9(
    v_kbps: int,
    tamanho_bytes: int,
    duracao_s: float,
) -> int:
    """Reduz proporcionalmente o bitrate de vídeo para a passada de fallback."""
    fator = BRUTO_16X9_ALVO_BYTES / max(tamanho_bytes, 1)
    proporcional = int(v_kbps * min(fator, 0.9))
    teorico = int(
        (BRUTO_16X9_ALVO_MB * 8192) / max(duracao_s, 1) - BRUTO_16X9_AUDIO_OVERHEAD_KBPS
    )
    candidato = min(proporcional, teorico) if teorico > 0 else proporcional
    novo_kbps = max(BRUTO_16X9_VBITRATE_FALLBACK_MIN_KBPS, candidato)
    if v_kbps > BRUTO_16X9_VBITRATE_FALLBACK_MIN_KBPS and novo_kbps >= v_kbps:
        novo_kbps = max(BRUTO_16X9_VBITRATE_FALLBACK_MIN_KBPS, v_kbps - 1)
    return novo_kbps


def _replace_atomico_com_retry(
    src: Path,
    dst: Path,
    tentativas: int = _REPLACE_TENTATIVAS,
    espera_inicial: float = _REPLACE_ESPERA_INICIAL,
    espera_maxima: float = _REPLACE_ESPERA_MAXIMA,
) -> None:
    """Substitui dst por src com retry progressivo contra locks transitórios no Windows (ex.: Google Drive)."""
    for tentativa in range(tentativas):
        try:
            os.replace(src, dst)
            return
        except (PermissionError, OSError):
            if tentativa >= tentativas - 1:
                raise
            espera = min(espera_inicial * (tentativa + 1), espera_maxima)
            time.sleep(espera)


def obter_duracao_video(caminho: Path) -> Optional[float]:
    """Retorna a duração do vídeo em segundos via ffprobe, ou None em caso de erro."""
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(caminho),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None

    if proc.returncode != 0:
        return None

    try:
        duracao = float((proc.stdout or "").strip())
    except ValueError:
        return None

    return duracao if duracao > 0 else None


def _montar_cmd_bruto_16x9(
    caminho_video: Path,
    inicio: float,
    duracao: float,
    destino: Path,
    v_kbps: int,
    usar_crf: bool,
) -> list[str]:
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{inicio:.3f}",
        "-i",
        str(caminho_video),
        "-t",
        f"{duracao:.3f}",
        "-vf",
        "scale=-2:'min(720,ih)'",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
    ]
    if usar_crf:
        cmd.extend(["-crf", "24", "-maxrate", f"{v_kbps}k", "-bufsize", f"{2 * v_kbps}k"])
    else:
        cmd.extend(["-b:v", f"{v_kbps}k", "-maxrate", f"{v_kbps}k", "-bufsize", f"{2 * v_kbps}k"])
    cmd.extend(
        [
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            str(destino),
        ]
    )
    return cmd

def garantir_pastas_edicao(
    fila_dir: Optional[Path] = None,
    editados_dir: Optional[Path] = None,
) -> tuple[Path, Path]:
    """Garante a existência das pastas da fila de edição e cortes editados."""
    destino_fila = fila_dir or FILA_EDICAO_DIR
    destino_editados = editados_dir or CORTES_EDITADOS_DIR
    destino_fila.mkdir(parents=True, exist_ok=True)
    destino_editados.mkdir(parents=True, exist_ok=True)
    return destino_fila, destino_editados


def _caminho_relativo_posix(caminho: Path) -> str:
    """Converte o caminho para relativo a BASE_DIR em POSIX, com fallback em temp/fila_edicao."""
    try:
        return caminho.resolve().relative_to(BASE_DIR.resolve()).as_posix()
    except ValueError:
        return f"temp/fila_edicao/{caminho.name}"


def _validar_video_16x9(caminho: Path) -> bool:
    """Valida via ffprobe se o arquivo existe, não está vazio e tem stream de vídeo válido."""
    if not caminho.exists() or not caminho.is_file() or caminho.stat().st_size <= 0:
        return False

    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,width,height",
                "-of",
                "json",
                str(caminho),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False

    if proc.returncode != 0:
        return False

    try:
        dados = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return False

    for stream in dados.get("streams", []):
        if stream.get("codec_type") == "video":
            try:
                largura = int(stream.get("width") or 0)
                altura = int(stream.get("height") or 0)
            except (TypeError, ValueError):
                continue
            if largura > 0 and altura > 0:
                return True

    return False


def extrair_bruto_16x9(
    caminho_video: Path,
    inicio: float,
    duracao: float,
    saida_video: Path,
) -> bool:
    """Extrai trecho 16:9 em 720p H.264/AAC com teto dinâmico < 9,5 MB e escrita atômica."""
    saida_video.parent.mkdir(parents=True, exist_ok=True)
    tmp_video = saida_video.with_suffix(".tmp.mp4")

    try:
        v_kbps = calcular_bitrate_video_bruto_16x9(duracao)
        cmd_inicial = _montar_cmd_bruto_16x9(
            caminho_video,
            inicio,
            duracao,
            tmp_video,
            v_kbps=v_kbps,
            usar_crf=True,
        )
        try:
            proc_inicial = subprocess.run(
                cmd_inicial,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError:
            return False

        if proc_inicial.returncode != 0 or not _validar_video_16x9(tmp_video):
            return False

        tamanho_bytes = tmp_video.stat().st_size
        if tamanho_bytes > BRUTO_16X9_LIMITE_BYTES:
            v_kbps_fallback = _calcular_bitrate_fallback_bruto_16x9(
                v_kbps,
                tamanho_bytes,
                duracao,
            )
            cmd_fallback = _montar_cmd_bruto_16x9(
                caminho_video,
                inicio,
                duracao,
                tmp_video,
                v_kbps=v_kbps_fallback,
                usar_crf=False,
            )
            try:
                proc_fallback = subprocess.run(
                    cmd_fallback,
                    capture_output=True,
                    text=True,
                    check=False,
                )
            except OSError:
                return False

            if proc_fallback.returncode != 0 or not _validar_video_16x9(tmp_video):
                return False
            if tmp_video.stat().st_size > BRUTO_16X9_LIMITE_BYTES:
                return False

        try:
            _replace_atomico_com_retry(tmp_video, saida_video)
        except OSError:
            return False

        return True
    finally:
        if tmp_video.exists():
            try:
                tmp_video.unlink()
            except OSError:
                pass


def localizar_srt_origem(
    video_path_str: str,
    caminho_video_resolvido: Path,
) -> Optional[Path]:
    """Procura o arquivo .srt correspondente ao vídeo de origem nos locais esperados."""
    nome_srt = Path(video_path_str).with_suffix(".srt").name
    candidatos = [
        caminho_video_resolvido.with_suffix(".srt"),
        TEMP_DIR / nome_srt,
        BASE_DIR / nome_srt,
    ]
    for candidato in candidatos:
        if candidato.exists() and candidato.is_file():
            return candidato
    return None


def _formatar_timestamp_srt(segundos: float) -> str:
    """Formata segundos em timestamp SRT padrão (HH:MM:SS,mmm), limitado a >= 0.0."""
    total_ms = round(max(0.0, float(segundos)) * 1000)
    horas, resto = divmod(total_ms, 3_600_000)
    minutos, resto = divmod(resto, 60_000)
    segs, millis = divmod(resto, 1_000)
    return f"{horas:02d}:{minutos:02d}:{segs:02d},{millis:03d}"


def _parsear_timestamp_srt(ts: str) -> float:
    """Converte timestamp SRT (HH:MM:SS,mmm ou HH:MM:SS.mmm) para segundos decimais."""
    normalizado = ts.strip().replace(",", ".")
    horas_str, minutos_str, segs_str = normalizado.split(":")
    return int(horas_str) * 3600 + int(minutos_str) * 60 + float(segs_str)


def recortar_srt_intervalo(
    srt_origem: Path,
    inicio: float,
    fim: float,
    srt_destino: Path,
) -> int:
    """Recorta e desloca legendas SRT para o intervalo [inicio, fim], retornando o total gravado."""
    conteudo = srt_origem.read_text(encoding="utf-8-sig")
    blocos_raw = re.split(r"\r?\n\r?\n", conteudo.strip()) if conteudo.strip() else []
    duracao_corte = fim - inicio
    blocos_saida: list[str] = []

    for bloco in blocos_raw:
        linhas = [linha.rstrip("\r") for linha in bloco.splitlines()]
        idx_ts = None
        match_ts = None
        for idx, linha in enumerate(linhas):
            match = _PADRAO_TIMESTAMP_SRT.search(linha)
            if match:
                idx_ts = idx
                match_ts = match
                break

        if match_ts is None or idx_ts is None:
            continue

        cue_start = _parsear_timestamp_srt(match_ts.group(1))
        cue_end = _parsear_timestamp_srt(match_ts.group(2))

        if not (cue_end > inicio and cue_start < fim):
            continue

        new_start = max(0.0, cue_start - inicio)
        new_end = min(duracao_corte, cue_end - inicio)
        if new_end <= new_start:
            continue

        texto_cue = "\n".join(linhas[idx_ts + 1 :]).strip()
        if not texto_cue:
            continue

        indice_novo = len(blocos_saida) + 1
        linha_tempo = (
            f"{_formatar_timestamp_srt(new_start)} --> {_formatar_timestamp_srt(new_end)}"
        )
        blocos_saida.append(f"{indice_novo}\n{linha_tempo}\n{texto_cue}")

    srt_destino.parent.mkdir(parents=True, exist_ok=True)
    conteudo_final = ("\n\n".join(blocos_saida) + "\n") if blocos_saida else ""
    srt_destino.write_text(conteudo_final, encoding="utf-8")
    return len(blocos_saida)


def _processar_bruto_16x9(
    tarefa: dict,
    fila_dir: Path,
    manifesto_completo: list[dict],
) -> tuple[dict, Optional[Path], Optional[str]]:
    """Extrai o bruto 16:9 e o SRT recortado de uma tarefa e atualiza o manifesto."""
    caminho_video_resolvido = localizar_video(tarefa["video_path"])
    nome_tarefa = tarefa["nome"]
    inicio = float(tarefa["start"])
    fim = float(tarefa["end"])
    duracao = fim - inicio

    saida_video = fila_dir / f"{tarefa['id']}_raw16x9.mp4"
    saida_srt = fila_dir / f"{tarefa['id']}.srt"

    if not caminho_video_resolvido.exists():
        print(f"[{tarefa['id']}] ❌ Erro: Vídeo '{tarefa['video_path']}' não encontrado em 'temp/' nem na raiz.")
        return (tarefa, None, "vídeo de origem não encontrado")

    print(
        f"[{tarefa['id']}] 🎬 Extraindo bruto 16:9 '{nome_tarefa}' a partir de '{caminho_video_resolvido.name}'..."
    )

    if not extrair_bruto_16x9(caminho_video_resolvido, inicio, duracao, saida_video):
        print(f" ❌ Erro ao extrair bruto 16:9 de '{nome_tarefa}'.\n")
        return (tarefa, None, "erro ao extrair bruto 16:9")

    srt_origem = localizar_srt_origem(tarefa["video_path"], caminho_video_resolvido)
    if srt_origem is not None:
        recortar_srt_intervalo(srt_origem, inicio, fim, saida_srt)
        srt_rel: Optional[str] = _caminho_relativo_posix(saida_srt)
    else:
        print(f"[{tarefa['id']}] ⚠️ SRT de origem não encontrado para '{tarefa['video_path']}'; seguindo sem legenda.")
        srt_rel = None

    tarefa["arquivo_bruto_16x9"] = _caminho_relativo_posix(saida_video)
    tarefa["srt_corte"] = srt_rel
    tarefa["modo"] = MODO_BRUTO_16X9
    tarefa["status"] = manifesto.STATUS_AGUARDANDO_EDICAO
    manifesto.salvar(manifesto_completo)

    print(f" ✅ Sucesso! Bruto 16:9 salvo em: {saida_video.resolve()}\n")
    return (tarefa, saida_video, None)


# =====================================================================
# 5. FUNÇÃO PRINCIPAL DE PROCESSAMENTO DOS CORTES
# =====================================================================

def recortar_videos_locais(modo: str, tarefas_a_renderizar: list[dict], manifesto_completo: list[dict]) -> list[dict]:
    print("Iniciando o processamento dos cortes locais...\n")

    if modo == MODO_BRUTO_16X9:
        fila_dir, _ = garantir_pastas_edicao()
        return [
            _processar_bruto_16x9(tarefa, fila_dir, manifesto_completo)
            for tarefa in tarefas_a_renderizar
        ]

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    sufixo_formato = SUFIXOS_MODO.get(modo, "corte")

    filtro_blur_centro = "delogo=x=280:y=520:w=520:h=60:show=0"
    filtro_blur_rodape = "delogo=x=300:y=1750:w=480:h=70:show=0"

    # Enquadramento intermediário (com barras)
    fator_largura = 1.05
    filtro_vertical_intermed = (
        f"crop='min(iw,ih*{fator_largura})':ih,"
        "scale=1080:1920:force_original_aspect_ratio=decrease,"
        "pad=1080:1920:(ow-iw)/2:(oh-ih)/2"
    )

    # 9:16 tela cheia real (preenche todo o visor sem barras)
    filtro_tela_cheia = "crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale=1080:1920"

    resultados = []

    for tarefa in tarefas_a_renderizar:
        caminho_video_resolvido = localizar_video(tarefa["video_path"])
        caminho_video = str(caminho_video_resolvido)
        nome_tarefa = tarefa["nome"]
        inicio = float(tarefa["start"])
        fim = float(tarefa["end"])
        duracao = fim - inicio

        nome_limpo = manifesto.nome_arquivo_limpo(nome_tarefa)
        saida = OUTPUT_DIR / f"corte_{tarefa['id']}_{sufixo_formato}_{nome_limpo}.mp4"

        if not caminho_video_resolvido.exists():
            print(f"[{tarefa['id']}] ❌ Erro: Vídeo '{tarefa['video_path']}' não encontrado em 'temp/' nem na raiz.")
            resultados.append((tarefa, None, "vídeo de origem não encontrado"))
            continue

        print(f"[{tarefa['id']}] 🎬 Processando '{nome_tarefa}' ({sufixo_formato}) a partir de '{caminho_video_resolvido.name}'...")

        opcoes_ffmpeg = {
            "vcodec": "libx264",
            "acodec": "aac",
            "video_bitrate": "4M",
            "audio_bitrate": "192k",
            "preset": "fast",
            "movflags": "+faststart"
        }

        if modo == "1":
            opcoes_ffmpeg["vf"] = filtro_vertical_intermed
        elif modo == "3":
            opcoes_ffmpeg["vf"] = f"scale=1080:1920,{filtro_blur_centro},{filtro_blur_rodape}"
        elif modo == "4":
            opcoes_ffmpeg["vf"] = f"{filtro_vertical_intermed},{filtro_blur_centro},{filtro_blur_rodape}"
        elif modo == "5":
            opcoes_ffmpeg["vf"] = filtro_tela_cheia

        try:
            stream = ffmpeg.input(caminho_video, ss=inicio, t=duracao)
            stream = ffmpeg.output(stream, str(saida), **opcoes_ffmpeg)
            ffmpeg.overwrite_output(stream).run(quiet=True)
            print(f" ✅ Sucesso! Vídeo salvo em: {saida.resolve()}\n")

            # Atualiza o manifesto imediatamente (não perde progresso se interrompido)
            tarefa["status"] = manifesto.STATUS_RENDERIZADO
            tarefa["arquivo_final"] = str(saida.relative_to(BASE_DIR))
            tarefa["modo"] = modo
            manifesto.salvar(manifesto_completo)
            resultados.append((tarefa, saida, None))
        except ffmpeg.Error as e:
            erro_detalhe = e.stderr.decode("utf-8", errors="ignore") if e.stderr else str(e)
            print(f" ❌ Erro no FFmpeg ao gerar '{nome_tarefa}':\n{erro_detalhe}\n")
            resultados.append((tarefa, None, "erro no FFmpeg"))
        except Exception as e:
            print(f" ❌ Erro ao gerar o corte '{nome_tarefa}': {e}\n")
            resultados.append((tarefa, None, str(e)))

    return resultados


def imprimir_resumo(resultados: list[tuple], modo: str) -> None:
    sufixo = SUFIXOS_MODO.get(modo, "corte")
    ok = [r for r in resultados if r[1] is not None]
    falhas = [r for r in resultados if r[1] is None]

    print("===================================================")
    print(f"🏁 Processo concluído! Modo {modo} ({sufixo}) | ✅ {len(ok)} | ❌ {len(falhas)}")
    print("===================================================")
    for tarefa, saida, _ in ok:
        print(f" • [{tarefa.get('horario_sugerido', '--:--')}] {tarefa['id']}: {saida.name}")
    for tarefa, _, motivo in falhas:
        print(f" ✖ {tarefa['id']}: {motivo}")
    if ok:
        if modo == MODO_BRUTO_16X9:
            print("\nOs arquivos 16:9 e .srt foram salvos na pasta 'temp/fila_edicao/'.")
        else:
            print("\nOs vídeos estão na pasta 'cortes_prontos/'.")


# =====================================================================
# 6. PONTO DE PARTIDA DO PROGRAMA
# =====================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Renderiza os cortes pendentes listados em temp/tarefas_corte.json."
    )
    parser.add_argument(
        "--modo",
        choices=sorted(SUFIXOS_MODO),
        help=f"Modo de corte (1 a 5 ou {MODO_BRUTO_16X9}). Sem esta opção, pergunta no terminal.",
    )
    parser.add_argument(
        "--id",
        action="append",
        dest="ids",
        help="Renderiza apenas este id do manifesto (pode repetir: --id A_1 --id A_2).",
    )
    parser.add_argument(
        "--todos",
        action="store_true",
        help="Re-renderiza todos os cortes não publicados (não só os pendentes).",
    )
    args = parser.parse_args()

    if args.modo == MODO_BRUTO_16X9:
        garantir_pastas_edicao()

    try:
        tarefas = manifesto.carregar()
    except Exception as e:
        print(f"❌ Não foi possível ler o manifesto: {e}")
        sys.exit(1)

    if not tarefas:
        print(f"❌ Manifesto vazio ou inexistente: {manifesto.MANIFESTO_FILE}")
        print("-> Execute primeiro: python analisar_srt.py")
        sys.exit(1)

    a_renderizar = selecionar_tarefas(tarefas, args.ids, args.todos)
    if not a_renderizar:
        print("✅ Nenhum corte pendente para renderizar.")
        print("-> Use --todos para re-renderizar ou --id <id> para um corte específico.")
        sys.exit(0)

    print(f"🎞️  {len(a_renderizar)} corte(s) para renderizar:")
    for t in a_renderizar:
        print(f"   - {t['id']} [{t.get('status')}] {t['nome']}")
    print()

    modo = args.modo or perguntar_modo_de_corte()
    resultados = recortar_videos_locais(modo, a_renderizar, tarefas)
    imprimir_resumo(resultados, modo)


if __name__ == "__main__":
    main()
