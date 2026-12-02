from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import manifesto

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
HISTORICO_SRT_FILE = BASE_DIR / "historico_srt_analisados.txt"

VIDEO_EXTS: set[str] = {
    ".mp4", ".mkv", ".avi", ".mov", ".webm",
    ".flv", ".wmv", ".m4v", ".mpg", ".mpeg", ".ts",
}

PREFIXOS_INTERNOS_TEMP: tuple[str, ...] = (
    "corte_", "gancho_", "conteudo_", "cartela_intro_", "norm_", "yt_upload_",
)

MAX_DIAS_AGUARDANDO_KWAI_PADRAO: int = 7


def _remover_arquivo_seguro(caminho: Path, simular: bool) -> tuple[bool, int, Optional[str]]:
    """Remove um arquivo em disco medindo seu tamanho; retorna (sucesso, bytes_liberados, erro)."""
    try:
        tamanho = caminho.stat().st_size
    except OSError as exc:
        return False, 0, str(exc)

    if simular:
        return True, tamanho, None

    try:
        caminho.unlink()
        return True, tamanho, None
    except OSError as exc:
        return False, 0, str(exc)


def _localizar_midia_tarefa(
    tarefa: dict[str, Any],
    base_dir: Path,
    output_dir: Path,
) -> Optional[Path]:
    """Localiza o arquivo de saída de uma tarefa via arquivo_final ou fallback em output_dir."""
    arquivo_final = tarefa.get("arquivo_final")
    if arquivo_final:
        candidato = Path(arquivo_final)
        if not candidato.is_absolute():
            candidato = base_dir / candidato
        if candidato.exists():
            return candidato

    tarefa_id = tarefa.get("id")
    if tarefa_id and output_dir.exists():
        matches = sorted(output_dir.glob(f"corte_{tarefa_id}_*.mp4"))
        if matches:
            return matches[0]

    return None


def carregar_historico_srt(historico_file: Path = HISTORICO_SRT_FILE) -> set[str]:
    """Carrega o conjunto de nomes de arquivos .srt já analisados."""
    if not historico_file.exists():
        return set()
    linhas = historico_file.read_text(encoding="utf-8", errors="ignore").splitlines()
    return {linha.strip() for linha in linhas if linha.strip()}


def video_original_elegivel(
    video_path: Path,
    tarefas: list[dict[str, Any]],
    analisados_srt: set[str],
    base_dir: Path = BASE_DIR,
    output_dir: Path = OUTPUT_DIR,
) -> tuple[bool, str]:
    """Verifica se um vídeo original em temp/ pode ser removido com segurança."""
    srt_name = video_path.with_suffix(".srt").name
    if srt_name not in analisados_srt:
        return False, "nao_analisado"

    tarefas_video = [t for t in tarefas if t.get("video_path") == video_path.name]
    for tarefa in tarefas_video:
        status = tarefa.get("status")
        if status == manifesto.STATUS_PENDENTE:
            return False, "possui_corte_pendente"
        if status == manifesto.STATUS_RENDERIZADO:
            midia = _localizar_midia_tarefa(tarefa, base_dir=base_dir, output_dir=output_dir)
            if midia is None or not midia.exists():
                return False, "corte_renderizado_invalido"
            try:
                if midia.stat().st_size <= 0:
                    return False, "corte_renderizado_invalido"
            except OSError:
                return False, "corte_renderizado_invalido"

    return True, "processado"


def limpar_videos_originais(
    tarefas: list[dict[str, Any]],
    temp_dir: Path = TEMP_DIR,
    output_dir: Path = OUTPUT_DIR,
    base_dir: Path = BASE_DIR,
    historico_file: Path = HISTORICO_SRT_FILE,
    simular: bool = False,
) -> dict[str, Any]:
    """Remove vídeos originais já processados em temp/ preservando .srt e cortes pendentes/inválidos."""
    resultado: dict[str, Any] = {
        "removidos": 0,
        "bytes_liberados": 0,
        "erros": 0,
        "arquivos": [],
    }
    if not temp_dir.exists():
        return resultado

    analisados_srt = carregar_historico_srt(historico_file)

    for item in sorted(temp_dir.iterdir()):
        if not item.is_file():
            continue
        if item.suffix.lower() not in VIDEO_EXTS:
            continue
        if item.name.startswith(PREFIXOS_INTERNOS_TEMP):
            continue

        elegivel, _ = video_original_elegivel(
            item,
            tarefas=tarefas,
            analisados_srt=analisados_srt,
            base_dir=base_dir,
            output_dir=output_dir,
        )
        if not elegivel:
            continue

        ok, bytes_lib, err = _remover_arquivo_seguro(item, simular=simular)
        if ok:
            resultado["removidos"] += 1
            resultado["bytes_liberados"] += bytes_lib
            resultado["arquivos"].append(str(item))
        else:
            resultado["erros"] += 1
            print(f"[limpeza] Aviso: falha ao remover {item.name}: {err}")

    return resultado


def corte_elegivel_remocao(
    tarefa: dict[str, Any],
    agora: Optional[datetime] = None,
    max_dias_aguardando_kwai: int = MAX_DIAS_AGUARDANDO_KWAI_PADRAO,
) -> tuple[bool, str]:
    """Verifica se um corte em cortes_prontos/ pode ser removido com base no status e TTL."""
    status = tarefa.get("status")
    eh_longo = tarefa.get("tipo") == "longo"

    if status in (manifesto.STATUS_EXPIRADO, manifesto.STATUS_DESCARTADO):
        return True, str(status)

    if eh_longo and status == manifesto.STATUS_PUBLICADO:
        return True, "longo_publicado_youtube"

    if not eh_longo and status == manifesto.STATUS_PUBLICADO:
        if bool(tarefa.get("publicado_kwai", False)):
            return True, "publicado_youtube_e_kwai"
        if max_dias_aguardando_kwai > 0:
            agora_dt = agora or datetime.now()
            data_ref = tarefa.get("publicado_em") or tarefa.get("criado_em")
            if data_ref:
                try:
                    dt = datetime.fromisoformat(str(data_ref))
                    if (agora_dt - dt).total_seconds() / 86400.0 > max_dias_aguardando_kwai:
                        return True, "expirado_fila_kwai"
                except (TypeError, ValueError):
                    pass

    return False, "ativo"


def limpar_cortes_prontos(
    tarefas: list[dict[str, Any]],
    output_dir: Path = OUTPUT_DIR,
    base_dir: Path = BASE_DIR,
    simular: bool = False,
    max_dias_aguardando_kwai: int = MAX_DIAS_AGUARDANDO_KWAI_PADRAO,
    agora: Optional[datetime] = None,
    atualizar_manifesto_fn: Optional[Callable[[dict[str, dict[str, Any]]], int]] = None,
) -> dict[str, Any]:
    """Remove mídias e thumbnails de cortes publicados, expirados ou descartados em cortes_prontos/."""
    resultado: dict[str, Any] = {
        "removidos": 0,
        "bytes_liberados": 0,
        "erros": 0,
        "arquivos": [],
    }
    updates: dict[str, dict[str, Any]] = {}

    for tarefa in tarefas:
        elegivel, motivo = corte_elegivel_remocao(
            tarefa,
            agora=agora,
            max_dias_aguardando_kwai=max_dias_aguardando_kwai,
        )
        if not elegivel:
            continue

        caminhos: list[Path] = []
        midia = _localizar_midia_tarefa(tarefa, base_dir=base_dir, output_dir=output_dir)
        if midia is not None and midia.exists():
            caminhos.append(midia)

        thumb_rel = tarefa.get("thumbnail_path")
        if thumb_rel:
            thumb_path = Path(thumb_rel)
            if not thumb_path.is_absolute():
                thumb_path = base_dir / thumb_path
            if thumb_path.exists():
                caminhos.append(thumb_path)

        if not caminhos:
            continue

        teve_erro = False
        for caminho in caminhos:
            ok, bytes_lib, err = _remover_arquivo_seguro(caminho, simular=simular)
            if ok:
                resultado["removidos"] += 1
                resultado["bytes_liberados"] += bytes_lib
                resultado["arquivos"].append(str(caminho))
            else:
                teve_erro = True
                resultado["erros"] += 1
                print(f"[limpeza] Aviso: falha ao remover {caminho.name}: {err}")

        tid = tarefa.get("id")
        if not simular and not teve_erro and tid:
            updates[str(tid)] = {
                "arquivo_removido_em": manifesto.agora_iso(),
                "motivo_remocao": motivo,
            }

    if updates:
        fn = atualizar_manifesto_fn or manifesto.atualizar_campos
        fn(updates)

    return resultado
