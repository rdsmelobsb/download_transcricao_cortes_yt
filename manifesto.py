"""
Manifesto de cortes: fonte única de verdade entre analisar_srt.py e cortes.py.

Arquivo: temp/tarefas_corte.json  (lista JSON acumulativa)

Cada item possui:
    id               str   Estável: "<video_id>_<n>" (ex.: "JHIJDjlMYNQ_1")
    ordem            int   Posição na grade diária do vídeo (1, 2, 3)
    horario_sugerido str   "11:30" | "17:30" | "20:30"
    nome             str   Nome curto sem acentos (usado no nome do arquivo)
    video_path       str   Nome do arquivo de vídeo de origem em temp/
    title            str
    start / end      float Segundos
    titulo_capa, texto_publicacao, hashtags
    status           str   "pendente" | "aguardando_edicao" | "editado_pronto" | "renderizado" | "publicado"
    criado_em        str   ISO 8601
    arquivo_final    str|None  Caminho relativo do último corte renderizado
    modo             str|None  Modo FFmpeg usado na última renderização
"""

import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
FILA_EDICAO_DIR = TEMP_DIR / "fila_edicao"
CORTES_EDITADOS_DIR = TEMP_DIR / "cortes_editados"
MANIFESTO_FILE = TEMP_DIR / "tarefas_corte.json"
MANIFESTO_LEGADO_FILE = TEMP_DIR / "tarefas_corte.legacy.json"
VIDEOS_VETADOS_FILE = TEMP_DIR / "videos_vetados.json"
LONGOS_INELEGIVEIS_FILE = TEMP_DIR / "longos_inelegiveis.json"

STATUS_PENDENTE = "pendente"
STATUS_AGUARDANDO_EDICAO = "aguardando_edicao"
STATUS_EDITADO_PRONTO = "editado_pronto"
STATUS_RENDERIZADO = "renderizado"
STATUS_PUBLICADO = "publicado"
STATUS_DESCARTADO = "descartado_afinidade"
STATUS_EXPIRADO = "expirado_timing"
STATUS_LONGO_INELEGIVEL_CURTO = "inelegivel_curto"
STATUS_ERRO_UPLOAD = "erro_upload"

# Nomes gerados pelo download.py: <YYYYMMDD>_<video_id_11_chars>_<titulo>.mp4
_PADRAO_ID_YOUTUBE = re.compile(r"^\d{8}_([A-Za-z0-9_-]{11})_")


# =====================================================================
# 1. IDS ESTÁVEIS E NOMES
# =====================================================================

def agora_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def chave_video(video_path: str) -> str:
    """
    Extrai uma chave estável do vídeo de origem.
    - '<YYYYMMDD>_<id>_<titulo>.mp4' -> '<id>' (ID do YouTube)
    - '<job_id>_raw.mp4'             -> '<job_id>'
    - Outros nomes                   -> 'v' + hash curto do nome
    """
    stem = Path(video_path).stem
    match = _PADRAO_ID_YOUTUBE.match(stem)
    if match:
        return match.group(1)
    if stem.endswith("_raw"):
        return stem[: -len("_raw")]
    return "v" + hashlib.sha1(stem.encode("utf-8")).hexdigest()[:8]


def gerar_id(video_path: str, n: int) -> str:
    return f"{chave_video(video_path)}_{n}"


def nome_arquivo_limpo(nome: str) -> str:
    """Mesma regra histórica usada pelo cortes.py para nomear os arquivos."""
    return re.sub(r'[\\/*?:"<>|]', "", nome).lower().replace(" ", "_")


# =====================================================================
# 2. LEITURA, ESCRITA E MIGRAÇÃO
# =====================================================================

_REPLACE_TENTATIVAS = 6
_REPLACE_ESPERA_INICIAL = 0.2
_REPLACE_ESPERA_MAXIMA = 1.0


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


def salvar(tarefas: list[dict[str, Any]]) -> None:
    """Grava o manifesto de forma atômica (evita arquivo corrompido se interrompido)."""
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = MANIFESTO_FILE.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(tarefas, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    _replace_atomico_com_retry(tmp, MANIFESTO_FILE)


def atualizar_campos(updates_by_id: dict[str, dict[str, Any]]) -> int:
    """
    Atualiza apenas campos específicos por ID diretamente sobre a versão mais
    recente do manifesto em disco (evita que processos concorrentes sobrescrevam
    alterações alheias, como YouTube x Kwai).
    """
    if not updates_by_id:
        return 0

    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = TEMP_DIR / ".manifesto.lock"
    inicio = time.time()
    adquirido = False
    while time.time() - inicio < 15.0:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            adquirido = True
            break
        except FileExistsError:
            # Remove lock órfão com mais de 30s
            try:
                if time.time() - lock_path.stat().st_mtime > 30.0:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            time.sleep(0.1)

    try:
        tarefas = carregar()
        atualizados = 0
        for t in tarefas:
            tid = t.get("id")
            if tid in updates_by_id:
                t.update(updates_by_id[tid])
                atualizados += 1
        if atualizados > 0:
            salvar(tarefas)
        return atualizados
    finally:
        if adquirido:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass


def atualizar_tarefa(tarefa_id: str, campos: dict[str, Any]) -> bool:
    """Atalho para atualizar apenas os campos de uma única tarefa no manifesto."""
    return atualizar_campos({tarefa_id: campos}) > 0


def _e_legado(tarefa: dict[str, Any]) -> bool:
    return not isinstance(tarefa.get("id"), str) or "status" not in tarefa


def _procurar_saida_legada(id_antigo: Any, nome: str) -> Optional[Path]:
    """Procura um corte já renderizado no formato antigo: corte_<idNumerico>_<modo>_<nome>.mp4"""
    if not OUTPUT_DIR.exists() or id_antigo is None:
        return None
    sufixo = f"_{nome_arquivo_limpo(nome)}.mp4"
    try:
        for p in OUTPUT_DIR.glob(f"corte_{id_antigo}_*"):
            if p.name.endswith(sufixo):
                return p
    except (OSError, ValueError):
        return None
    return None


def _migrar_legado(tarefas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Converte ids numéricos globais para ids estáveis por vídeo e infere o status."""
    contagem: dict[str, int] = {}
    migradas = []
    for t in tarefas:
        video = t["video_path"]
        contagem[video] = contagem.get(video, 0) + 1
        n = contagem[video]

        novo = dict(t)
        id_antigo = t.get("id")
        novo["id"] = gerar_id(video, n)
        novo["ordem"] = n
        novo.setdefault("status", STATUS_PENDENTE)
        novo.setdefault("criado_em", agora_iso())
        novo.setdefault("arquivo_final", None)
        novo.setdefault("modo", None)

        saida = _procurar_saida_legada(id_antigo, t.get("nome", ""))
        if saida is not None and novo["status"] == STATUS_PENDENTE:
            novo["status"] = STATUS_RENDERIZADO
            novo["arquivo_final"] = str(saida.relative_to(BASE_DIR))

        migradas.append(novo)
    return migradas


def carregar() -> list[dict[str, Any]]:
    """Carrega o manifesto (migrando automaticamente o formato antigo, com backup)."""
    if not MANIFESTO_FILE.exists():
        return []

    dados = json.loads(MANIFESTO_FILE.read_text(encoding="utf-8"))
    if not isinstance(dados, list):
        raise ValueError(f"'{MANIFESTO_FILE.name}' deve conter uma lista JSON.")

    if any(_e_legado(t) for t in dados):
        if not MANIFESTO_LEGADO_FILE.exists():
            shutil.copy2(MANIFESTO_FILE, MANIFESTO_LEGADO_FILE)
        dados = _migrar_legado(dados)
        salvar(dados)
        print(
            f"ℹ️  Manifesto antigo migrado para ids estáveis "
            f"(backup: {MANIFESTO_LEGADO_FILE.name})."
        )
    return dados


def _carregar_mapa_json(alvo: Path, mensagem_erro_tipo: str) -> dict[str, dict[str, Any]]:
    if not alvo.exists():
        return {}
    conteudo = alvo.read_text(encoding="utf-8").strip()
    if not conteudo:
        return {}
    dados = json.loads(conteudo)
    if not isinstance(dados, dict):
        raise ValueError(mensagem_erro_tipo.format(nome=alvo.name))
    return dados


def _salvar_mapa_json(alvo: Path, dados: dict[str, dict[str, Any]]) -> None:
    alvo.parent.mkdir(parents=True, exist_ok=True)
    tmp = alvo.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(dados, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    _replace_atomico_com_retry(tmp, alvo)


def _resolver_arquivo_vetados(vetados_file: Optional[Path]) -> Path:
    return vetados_file if vetados_file is not None else VIDEOS_VETADOS_FILE


def carregar_videos_vetados(vetados_file: Optional[Path] = None) -> dict[str, dict[str, Any]]:
    """Carrega o registro de vídeos vetados pela curadoria editorial."""
    return _carregar_mapa_json(
        _resolver_arquivo_vetados(vetados_file),
        "'{nome}' deve conter um objeto JSON mapeando video_id -> veto.",
    )


def salvar_videos_vetados(
    vetados: dict[str, dict[str, Any]],
    vetados_file: Optional[Path] = None,
) -> None:
    """Grava o registro de vídeos vetados de forma atômica em UTF-8."""
    _salvar_mapa_json(_resolver_arquivo_vetados(vetados_file), vetados)


def registrar_video_vetado(
    video_path: str,
    motivo: str,
    origem: str = "analisar_srt",
    nota_afinidade: Optional[int] = None,
    categoria_editorial: Optional[str] = None,
    vetados_file: Optional[Path] = None,
) -> dict[str, Any]:
    """Registra (ou atualiza) um vídeo vetado pela curadoria usando sua chave estável."""
    chave = chave_video(video_path)
    vetados = carregar_videos_vetados(vetados_file=vetados_file)
    registro: dict[str, Any] = {
        "video_id": chave,
        "video_path": Path(video_path).name,
        "motivo": motivo,
        "origem": origem,
        "nota_afinidade": nota_afinidade,
        "categoria_editorial": categoria_editorial,
        "vetado_em": agora_iso(),
    }
    vetados[chave] = registro
    salvar_videos_vetados(vetados, vetados_file=vetados_file)
    return registro


def remover_video_vetado(video_path: str, vetados_file: Optional[Path] = None) -> bool:
    """Remove o veto de um vídeo caso uma reanálise passe a aprová-lo."""
    chave = chave_video(video_path)
    vetados = carregar_videos_vetados(vetados_file=vetados_file)
    if chave not in vetados:
        return False
    del vetados[chave]
    salvar_videos_vetados(vetados, vetados_file=vetados_file)
    return True


def video_esta_vetado(
    video_path: str,
    vetados_file: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Retorna os metadados de veto se o vídeo estiver vetado, ou None."""
    chave = chave_video(video_path)
    vetados = carregar_videos_vetados(vetados_file=vetados_file)
    return vetados.get(chave)


def _resolver_arquivo_inelegiveis(arquivo: Optional[Path]) -> Path:
    return arquivo if arquivo is not None else LONGOS_INELEGIVEIS_FILE


def carregar_longos_inelegiveis(arquivo: Optional[Path] = None) -> dict[str, dict[str, Any]]:
    """Carrega o registro de vídeos inelegíveis para produção de longo (ex.: duração curta)."""
    return _carregar_mapa_json(
        _resolver_arquivo_inelegiveis(arquivo),
        "'{nome}' deve conter um objeto JSON mapeando video_id -> inelegível.",
    )


def salvar_longos_inelegiveis(
    dados: dict[str, dict[str, Any]],
    arquivo: Optional[Path] = None,
) -> None:
    """Grava o registro de vídeos inelegíveis de forma atômica em UTF-8."""
    _salvar_mapa_json(_resolver_arquivo_inelegiveis(arquivo), dados)


def registrar_longo_inelegivel(
    video_path: str,
    duracao_seg: float,
    motivo: str = STATUS_LONGO_INELEGIVEL_CURTO,
    origem: str = "ponte_shorts_longos",
    duracao_minima_seg: Optional[int] = None,
    arquivo: Optional[Path] = None,
) -> dict[str, Any]:
    """Registra (ou atualiza) um vídeo inelegível para longo usando sua chave estável."""
    chave = chave_video(video_path)
    dados = carregar_longos_inelegiveis(arquivo=arquivo)
    registro: dict[str, Any] = {
        "video_id": chave,
        "video_path": Path(video_path).name,
        "status": motivo,
        "duracao_seg": int(round(duracao_seg)),
        "duracao_minima_seg": duracao_minima_seg,
        "origem": origem,
        "registrado_em": agora_iso(),
    }
    dados[chave] = registro
    salvar_longos_inelegiveis(dados, arquivo=arquivo)
    return registro


def longo_esta_inelegivel(
    video_path: str,
    arquivo: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Retorna os metadados de inelegibilidade do vídeo, ou None."""
    return carregar_longos_inelegiveis(arquivo=arquivo).get(chave_video(video_path))


# =====================================================================
# 3. OPERAÇÕES DE ALTO NÍVEL
# =====================================================================

def substituir_cortes_do_video(
    tarefas: list[dict[str, Any]],
    video_path: str,
    cortes: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Substitui os cortes de UM vídeo, preservando os de todos os outros.

    - Cortes já 'publicado' do mesmo vídeo nunca são removidos (evita republicar).
    - Retorna (nova_lista, sobrescritas), onde 'sobrescritas' são os cortes já
      'renderizado' que foram substituídos (para avisar o usuário).
    """
    do_video = [t for t in tarefas if t["video_path"] == video_path]
    publicados = [t for t in do_video if t.get("status") == STATUS_PUBLICADO]
    removidas = [t for t in do_video if t.get("status") != STATUS_PUBLICADO]
    sobrescritas = [t for t in removidas if t.get("status") in (STATUS_RENDERIZADO, STATUS_AGUARDANDO_EDICAO, STATUS_EDITADO_PRONTO)]

    restantes = [t for t in tarefas if t["video_path"] != video_path] + publicados

    offset = len(publicados)
    novas = []
    for i, corte in enumerate(cortes, start=1):
        item = {
            "id": gerar_id(video_path, offset + i),
            "ordem": i,
            "horario_sugerido": corte["horario_sugerido"],
            "nome": corte["nome"],
            "video_path": video_path,
            "title": corte["title"],
            "start": corte["start"],
            "end": corte["end"],
            "titulo_capa": corte.get("titulo_capa", ""),
            "texto_publicacao": corte.get("texto_publicacao", ""),
            "hashtags": corte.get("hashtags", ""),
            "status": corte.get("status", STATUS_PENDENTE),
            "criado_em": agora_iso(),
            "arquivo_final": None,
            "modo": None,
        }
        for campo_extra in (
            "nota_afinidade",
            "categoria_editorial",
            "justificativa_afinidade",
            "abertura_score",
            "packaging_score",
            "resumo_topo_seo",
            "queries_busca",
            "tags_seo",
            "seo_score",
        ):
            if campo_extra in corte and corte[campo_extra] is not None:
                item[campo_extra] = corte[campo_extra]
        novas.append(item)

    return restantes + novas, sobrescritas


def sanear_orfaos_renderizados(
    tarefas: list[dict[str, Any]],
    base_dir: Path = BASE_DIR,
    output_dir: Path = OUTPUT_DIR,
    temp_dir: Path = TEMP_DIR,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Remove registros órfãos com status 'renderizado' cujo arquivo final em
    cortes_prontos/ e o vídeo de origem em temp/ não existem mais (e sem upload
    no YouTube), evitando ruído e divergência no manifesto.
    Retorna (tarefas_limpas, orfaos_removidos).
    """
    limpas: list[dict[str, Any]] = []
    removidos: list[dict[str, Any]] = []

    for tarefa in tarefas:
        if tarefa.get("status") != STATUS_RENDERIZADO:
            limpas.append(tarefa)
            continue

        if tarefa.get("youtube_video_id"):
            limpas.append(tarefa)
            continue

        tem_midia = False
        arquivo_final = tarefa.get("arquivo_final")
        if arquivo_final:
            candidato = Path(arquivo_final)
            if not candidato.is_absolute():
                candidato = base_dir / candidato
            if candidato.exists():
                tem_midia = True

        tid = tarefa.get("id")
        if not tem_midia and tid and output_dir.exists():
            if any(p.suffix.lower() == ".mp4" for p in output_dir.glob(f"corte_{tid}_*")):
                tem_midia = True

        if tem_midia:
            limpas.append(tarefa)
            continue

        video_orig = tarefa.get("video_path")
        if video_orig and temp_dir.exists():
            if (temp_dir / Path(str(video_orig)).name).exists():
                limpas.append(tarefa)
                continue

        removidos.append(tarefa)

    return limpas, removidos
