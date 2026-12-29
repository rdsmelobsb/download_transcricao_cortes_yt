import argparse
import json
import time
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

YOUTUBE_LOCK_FILE = TEMP_DIR / ".pipeline_youtube.lock"
FILA_EDICAO_DIR = TEMP_DIR / "fila_edicao"
CORTES_EDITADOS_DIR = TEMP_DIR / "cortes_editados"

STATUS_PROTEGIDOS_FILA_EDICAO: set[str] = {
    manifesto.STATUS_PENDENTE,
    manifesto.STATUS_AGUARDANDO_EDICAO,
    manifesto.STATUS_EDITADO_PRONTO,
    manifesto.STATUS_RENDERIZADO,
}
STATUS_LIMPAVEIS_FILA_EDICAO: set[str] = {
    manifesto.STATUS_PUBLICADO,
    manifesto.STATUS_EXPIRADO,
    manifesto.STATUS_DESCARTADO,
}

CACHES_PRESERVADOS_TEMP: set[str] = {
    "norm_abertura_16x9.mp4",
    "norm_encerramento_16x9.mp4",
    "norm_selo_9x16.mp4",
}

PADROES_TEMPORARIOS_TEMP: tuple[str, ...] = (
    "gancho_*.mp4",
    "conteudo_*.mp4",
    "cartela_intro_*.mp4",
    "intro_*.mp3",
    "frame_cartela_intro_*.png",
    "lista_concat_longo.txt",
    "yt_upload_*.mp4",
    "norm_yt_*.mp4",
    "concat_yt_*.txt",
)

MIN_IDADE_PART_SEG_PADRAO: int = 2 * 3600

PADROES_DOWNLOADS_PARCIAIS_TEMP: tuple[str, ...] = (
    "*.part",
    "*.part-Frag*",
    "*.ytdl",
)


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


def _resolver_caminho_relativo(caminho: str | Path, base_dir: Path) -> Path:
    """Resolve um caminho relativo contra base_dir mantendo caminhos absolutos."""
    p = Path(caminho)
    return p if p.is_absolute() else base_dir / p


def _primeiro_arquivo_existente(candidatos: list[Path]) -> Optional[Path]:
    """Retorna o primeiro caminho existente que seja um arquivo regular."""
    for candidato in candidatos:
        if candidato.exists() and candidato.is_file():
            return candidato
    return None


def _arquivo_valido(caminho: Optional[Path]) -> bool:
    """Verifica se o caminho existe e tem tamanho maior que zero bytes."""
    if caminho is None or not caminho.exists():
        return False
    try:
        return caminho.stat().st_size > 0
    except OSError:
        return False


def _localizar_midia_tarefa(
    tarefa: dict[str, Any],
    base_dir: Path,
    output_dir: Path,
) -> Optional[Path]:
    """Localiza o arquivo de saída de uma tarefa via arquivo_final ou fallback em output_dir."""
    arquivo_final = tarefa.get("arquivo_final")
    if arquivo_final:
        candidato = _resolver_caminho_relativo(arquivo_final, base_dir)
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
        if status == manifesto.STATUS_AGUARDANDO_EDICAO:
            candidatos_bruto: list[Path] = []
            arquivo_bruto = tarefa.get("arquivo_bruto_16x9")
            if arquivo_bruto:
                candidatos_bruto.append(_resolver_caminho_relativo(arquivo_bruto, base_dir))
            tid = tarefa.get("id")
            if tid:
                candidatos_bruto.append(base_dir / "temp" / "fila_edicao" / f"{tid}_raw16x9.mp4")
            midia_bruta = _primeiro_arquivo_existente(candidatos_bruto)
            if not _arquivo_valido(midia_bruta):
                return False, "corte_bruto_16x9_invalido"
        if status == manifesto.STATUS_EDITADO_PRONTO:
            candidatos_editado: list[Path] = []
            midia_editada = _localizar_midia_tarefa(tarefa, base_dir=base_dir, output_dir=output_dir)
            if midia_editada is not None:
                candidatos_editado.append(midia_editada)
            tid = tarefa.get("id")
            if tid:
                editados_dir = base_dir / "temp" / "cortes_editados"
                candidatos_editado.extend([
                    editados_dir / f"{tid}_reelv3.mp4",
                    editados_dir / f"{tid}.mp4",
                ])
            alvo_editado = _primeiro_arquivo_existente(candidatos_editado)
            if not _arquivo_valido(alvo_editado):
                return False, "corte_editado_invalido"
        if status == manifesto.STATUS_RENDERIZADO:
            midia = _localizar_midia_tarefa(tarefa, base_dir=base_dir, output_dir=output_dir)
            if not _arquivo_valido(midia):
                return False, "corte_renderizado_invalido"

    demanda_file = base_dir / "temp" / "demanda_longos.json"
    if demanda_file.exists():
        try:
            chave = manifesto.chave_video(video_path.name)
            demandas = json.loads(demanda_file.read_text(encoding="utf-8"))
            em_demanda = any(d.get("chave_video") == chave for d in demandas)
            tem_longo = any(
                t.get("tipo") == "longo" and manifesto.chave_video(str(t.get("video_path") or "")) == chave
                for t in tarefas
            )
            if em_demanda and not tem_longo:
                idade_horas = (datetime.now().timestamp() - video_path.stat().st_mtime) / 3600.0
                if idade_horas <= 48.0:
                    return False, "aguardando_longo_demanda"
        except Exception:
            pass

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
        vistos_resolved: set[Path] = set()

        def _adicionar_candidato(candidato: Optional[Path]) -> None:
            if candidato is None or not candidato.exists() or not candidato.is_file():
                return
            resolvido = candidato.resolve()
            if resolvido not in vistos_resolved:
                vistos_resolved.add(resolvido)
                caminhos.append(candidato)

        midia = _localizar_midia_tarefa(tarefa, base_dir=base_dir, output_dir=output_dir)
        _adicionar_candidato(midia)

        tid = tarefa.get("id")
        if tid:
            editados_dir = base_dir / "temp" / "cortes_editados"
            _adicionar_candidato(editados_dir / f"{tid}_reelv3.mp4")
            _adicionar_candidato(editados_dir / f"{tid}.mp4")

        thumb_rel = tarefa.get("thumbnail_path")
        if thumb_rel:
            _adicionar_candidato(_resolver_caminho_relativo(thumb_rel, base_dir))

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


def limpar_fila_edicao(
    tarefas: list[dict[str, Any]],
    fila_edicao_dir: Optional[Path] = None,
    base_dir: Path = BASE_DIR,
    simular: bool = False,
) -> dict[str, Any]:
    """Remove clipes brutos 16:9 e SRTs da fila de edição apenas para tarefas finalizadas ou descartadas."""
    resultado: dict[str, Any] = {
        "removidos": 0,
        "bytes_liberados": 0,
        "erros": 0,
        "arquivos": [],
    }
    alvo_dir = fila_edicao_dir if fila_edicao_dir is not None else (base_dir / "temp" / "fila_edicao")
    if not alvo_dir.exists():
        return resultado

    alvo_dir_resolved = alvo_dir.resolve()
    vistos_resolved: set[Path] = set()

    for tarefa in tarefas:
        if tarefa.get("status") not in STATUS_LIMPAVEIS_FILA_EDICAO:
            continue

        candidatos: list[Path] = []
        for campo in ("arquivo_bruto_16x9", "srt_corte"):
            valor = tarefa.get(campo)
            if valor:
                candidatos.append(_resolver_caminho_relativo(valor, base_dir))

        tid = tarefa.get("id")
        if tid:
            candidatos.extend([
                alvo_dir / f"{tid}_raw16x9.mp4",
                alvo_dir / f"{tid}.srt",
            ])

        for caminho in candidatos:
            if not caminho.exists() or not caminho.is_file():
                continue
            resolvido = caminho.resolve()
            if resolvido == alvo_dir_resolved:
                continue
            try:
                resolvido.relative_to(alvo_dir_resolved)
            except ValueError:
                continue
            if resolvido in vistos_resolved:
                continue
            vistos_resolved.add(resolvido)

            ok, bytes_lib, err = _remover_arquivo_seguro(caminho, simular=simular)
            if ok:
                resultado["removidos"] += 1
                resultado["bytes_liberados"] += bytes_lib
                resultado["arquivos"].append(str(caminho))
            else:
                resultado["erros"] += 1
                print(f"[limpeza] Aviso: falha ao remover {caminho.name}: {err}")

    return resultado


def pipeline_youtube_ativo(
    lock_file: Path = YOUTUBE_LOCK_FILE,
    max_idade_seg: int = 3 * 3600,
    agora_ts: Optional[float] = None,
) -> bool:
    """Retorna True se existe lockfile recente indicando pipeline YouTube em execução."""
    if not lock_file.exists():
        return False
    try:
        mtime = lock_file.stat().st_mtime
    except OSError:
        return False
    agora = time.time() if agora_ts is None else agora_ts
    return (agora - mtime) < max_idade_seg


def limpar_temporarios_internos(
    temp_dir: Path = TEMP_DIR,
    simular: bool = False,
    ignorar_lock: bool = False,
    lock_file: Optional[Path] = None,
    min_idade_part_seg: int = MIN_IDADE_PART_SEG_PADRAO,
    agora_ts: Optional[float] = None,
) -> dict[str, Any]:
    """Remove sobras temporárias internas e downloads parciais antigos (*.part, *.part-Frag*, *.ytdl) em temp/."""
    resultado: dict[str, Any] = {
        "removidos": 0,
        "bytes_liberados": 0,
        "erros": 0,
        "arquivos": [],
        "pulado_por_lock": False,
    }
    lock_alvo = lock_file if lock_file is not None else (temp_dir / ".pipeline_youtube.lock")
    if not ignorar_lock and pipeline_youtube_ativo(lock_alvo):
        print("[limpeza] Aviso: lock ativo do pipeline YouTube detectado; pulando temporários internos.")
        resultado["pulado_por_lock"] = True
        return resultado

    if not temp_dir.exists():
        return resultado

    vistos: set[Path] = set()
    for padrao in PADROES_TEMPORARIOS_TEMP:
        for caminho in sorted(temp_dir.glob(padrao)):
            if caminho in vistos or not caminho.is_file():
                continue
            vistos.add(caminho)
            if caminho.name in CACHES_PRESERVADOS_TEMP:
                continue
            ok, bytes_lib, err = _remover_arquivo_seguro(caminho, simular=simular)
            if ok:
                resultado["removidos"] += 1
                resultado["bytes_liberados"] += bytes_lib
                resultado["arquivos"].append(str(caminho))
            else:
                resultado["erros"] += 1
                print(f"[limpeza] Aviso: falha ao remover {caminho.name}: {err}")

    agora = time.time() if agora_ts is None else agora_ts
    for padrao in PADROES_DOWNLOADS_PARCIAIS_TEMP:
        for caminho in sorted(temp_dir.glob(padrao)):
            if caminho in vistos or not caminho.is_file():
                continue
            if caminho.name in CACHES_PRESERVADOS_TEMP:
                continue
            try:
                mtime = caminho.stat().st_mtime
            except OSError as exc:
                resultado["erros"] += 1
                print(f"[limpeza] Aviso: falha ao ler data de {caminho.name}: {exc}")
                continue
            if (agora - mtime) < min_idade_part_seg:
                continue
            vistos.add(caminho)
            ok, bytes_lib, err = _remover_arquivo_seguro(caminho, simular=simular)
            if ok:
                resultado["removidos"] += 1
                resultado["bytes_liberados"] += bytes_lib
                resultado["arquivos"].append(str(caminho))
            else:
                resultado["erros"] += 1
                print(f"[limpeza] Aviso: falha ao remover {caminho.name}: {err}")

    return resultado


def _formatar_tamanho(total_bytes: int) -> str:
    """Formata bytes em MB ou GB para resumo de limpeza."""
    gb = total_bytes / (1024 ** 3)
    if gb >= 1.0:
        return f"{gb:.2f} GB"
    mb = total_bytes / (1024 ** 2)
    return f"{mb:.2f} MB"


def executar_limpeza(
    simular: bool = False,
    somente_originais: bool = False,
    somente_cortes: bool = False,
    somente_temporarios: bool = False,
    max_dias_kwai: int = MAX_DIAS_AGUARDANDO_KWAI_PADRAO,
    ignorar_lock: bool = False,
) -> dict[str, dict[str, Any]]:
    """Executa as rotinas de limpeza selecionadas e imprime resumo formatado."""
    executar_todas = not (somente_originais or somente_cortes or somente_temporarios)
    resultados: dict[str, dict[str, Any]] = {}
    tarefas: Optional[list[dict[str, Any]]] = None

    if executar_todas or somente_originais:
        tarefas = manifesto.carregar()
        resultados["originais"] = limpar_videos_originais(tarefas, simular=simular)

    if executar_todas or somente_cortes:
        if tarefas is None:
            tarefas = manifesto.carregar()
        resultados["cortes"] = limpar_cortes_prontos(
            tarefas,
            max_dias_aguardando_kwai=max_dias_kwai,
            simular=simular,
        )
        resultados["fila_edicao"] = limpar_fila_edicao(tarefas, simular=simular)

    if executar_todas or somente_temporarios:
        resultados["temporarios"] = limpar_temporarios_internos(
            simular=simular,
            ignorar_lock=ignorar_lock,
        )

    total_removidos = sum(r.get("removidos", 0) for r in resultados.values())
    total_bytes = sum(r.get("bytes_liberados", 0) for r in resultados.values())
    total_erros = sum(r.get("erros", 0) for r in resultados.values())
    modo = "SIMULAÇÃO" if simular else "EXECUÇÃO"
    print(
        f"[limpeza] ({modo}) Removidos: {total_removidos} arquivo(s), "
        f"Liberados: {_formatar_tamanho(total_bytes)}, Erros: {total_erros}"
    )
    return resultados


def arquivar_brutos_legados(
    tarefas: list[dict[str, Any]],
    simular: bool = False,
    atualizar_manifesto_fn: Optional[Callable[[dict[str, dict[str, Any]]], int]] = None,
) -> dict[str, Any]:
    """Arquiva Shorts brutos legados (renderizado pré-reelv3 sem YouTube) como expirado_timing."""
    alvos = [
        t
        for t in tarefas
        if (
            t.get("tipo") != "longo"
            and t.get("status") == manifesto.STATUS_RENDERIZADO
            and not bool(t.get("editado_reelv3"))
            and not t.get("youtube_video_id")
        )
    ]

    updates: dict[str, dict[str, Any]] = {}
    for t in alvos:
        tid = t.get("id")
        if tid:
            updates[str(tid)] = {
                "status": manifesto.STATUS_EXPIRADO,
                "motivo_arquivamento": "backlog_bruto_pre_reelv3",
                "arquivado_em": manifesto.agora_iso(),
            }

    if not simular and updates:
        fn = atualizar_manifesto_fn or manifesto.atualizar_campos
        fn(updates)

    modo = "DRY-RUN / SIMULAÇÃO" if simular else "EXECUÇÃO"
    print(f"[limpeza] ({modo}) Arquivar brutos legados pré-reelv3: {len(alvos)} alvo(s).")
    for t in alvos:
        tid = t.get("id") or "-"
        criado_em = t.get("criado_em") or "-"
        title = t.get("title") or "-"
        print(f"  - {tid} | {criado_em} | {title}")
    print(
        "[limpeza] Tarefas publicadas, agendadas (youtube_video_id), "
        "longos, editadas via reelv3 e aguardando edição preservadas intactas."
    )

    return {
        "arquivados": len(alvos),
        "ids": [str(t.get("id")) for t in alvos if t.get("id")],
        "simulado": simular,
    }


def main(argv: Optional[list[str]] = None) -> None:
    """Ponto de entrada CLI para limpeza automática de disco."""
    parser = argparse.ArgumentParser(description="Limpeza automática de disco do pipeline de cortes.")
    parser.add_argument(
        "--simular",
        "--dry-run",
        dest="simular",
        action="store_true",
        help="Simula a limpeza sem remover arquivos.",
    )
    parser.add_argument("--somente-originais", action="store_true", help="Limpa apenas vídeos originais em temp/.")
    parser.add_argument("--somente-cortes", action="store_true", help="Limpa apenas cortes prontos elegíveis.")
    parser.add_argument("--somente-temporarios", action="store_true", help="Limpa apenas sobras temporárias internas.")
    parser.add_argument(
        "--max-dias-kwai",
        type=int,
        default=MAX_DIAS_AGUARDANDO_KWAI_PADRAO,
        help="Dias máximos aguardando publicação no Kwai antes de expirar.",
    )
    parser.add_argument("--ignorar-lock", action="store_true", help="Ignora lock ativo do pipeline YouTube.")
    parser.add_argument(
        "--arquivar-brutos-legados",
        action="store_true",
        help="Arquiva Shorts brutos renderizados pré-reelv3 sem publicação no YouTube.",
    )
    args = parser.parse_args(argv)

    if args.arquivar_brutos_legados:
        arquivar_brutos_legados(manifesto.carregar(), simular=args.simular)
        return

    executar_limpeza(
        simular=args.simular,
        somente_originais=args.somente_originais,
        somente_cortes=args.somente_cortes,
        somente_temporarios=args.somente_temporarios,
        max_dias_kwai=args.max_dias_kwai,
        ignorar_lock=args.ignorar_lock,
    )


if __name__ == "__main__":
    main()
