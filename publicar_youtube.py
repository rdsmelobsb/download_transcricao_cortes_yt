"""
Publicador de Vídeos no YouTube via YouTube Data API v3 com Agendador Inteligente.

Lê os cortes com status 'renderizado' em temp/tarefas_corte.json, calcula uma
agenda livre de colisões via agendador.py (respeitando slots ocupados, espaçamento
mínimo entre Shorts e diversidade temática), faz o upload via API oficial e
atualiza o manifesto com data/hora exata de publicação.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import google_auth_httplib2
import google_auth_oauthlib.flow
import googleapiclient.discovery
import googleapiclient.errors
import httplib2
import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.http import MediaFileUpload

import agendador
import manifesto
import otimizador_youtube_ptbr
import ponderador_fila

# =====================================================================
# 1. CONFIGURAÇÃO E ESCOPO OAUTH
# =====================================================================

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
CLIENT_SECRETS_FILE = BASE_DIR / "client_secrets.json"
TOKEN_FILE = BASE_DIR / "token.json"

SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]
API_SERVICE_NAME = "youtube"
API_VERSION = "v3"
OAUTH_REFRESH_TIMEOUT_SEG = 30
OAUTH_SERVER_TIMEOUT_SEG = 120
YOUTUBE_API_HTTP_TIMEOUT_SEG = 120


# =====================================================================
# 2. AUTENTICAÇÃO OAUTH2 (GOOGLE)
# =====================================================================

def _configurar_stdout_line_buffered() -> None:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass


def _criar_request_oauth(timeout_seg: int = OAUTH_REFRESH_TIMEOUT_SEG) -> Request:
    session = requests.Session()
    orig_request = session.request

    def _timed_request(*args, **kwargs):
        kwargs.setdefault("timeout", timeout_seg)
        return orig_request(*args, **kwargs)

    session.request = _timed_request
    return Request(session=session)


def _execucao_nao_interativa(nao_interativo: Optional[bool] = None) -> bool:
    if nao_interativo is not None:
        return bool(nao_interativo)
    env_flag = os.environ.get("PIPELINE_NAO_INTERATIVO", "").strip().lower()
    if env_flag in ("1", "true", "yes", "sim"):
        return True
    try:
        return not bool(sys.stdin and sys.stdin.isatty())
    except (AttributeError, OSError, ValueError):
        return True


def _criar_http_youtube(timeout_seg: int = YOUTUBE_API_HTTP_TIMEOUT_SEG) -> httplib2.Http:
    http_client = httplib2.Http(timeout=timeout_seg)
    # 308 Resume Incomplete é usado pela Google Resumable Upload API (YouTube/Drive),
    # não como redirect HTTP — manter 308 em redirect_codes quebra uploads > 1 chunk.
    if hasattr(http_client, "redirect_codes"):
        http_client.redirect_codes = http_client.redirect_codes - {308}
    return http_client


def obter_servico_youtube(
    nao_interativo: Optional[bool] = None,
    oauth_timeout_seg: int = OAUTH_SERVER_TIMEOUT_SEG,
    forcar_reautenticacao: bool = False,
):
    """Autentica o usuário via OAuth2 gerando e reutilizando o token.json."""
    if not CLIENT_SECRETS_FILE.exists():
        print(f"❌ Arquivo '{CLIENT_SECRETS_FILE.name}' não encontrado na raiz do projeto!", flush=True)
        print("-> Baixe o JSON de credenciais OAuth (Desktop) no Google Cloud Console.", flush=True)
        sys.exit(1)

    creds = None
    erro_refresh: Optional[Exception] = None
    if not forcar_reautenticacao and TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(_criar_request_oauth())
            except Exception as e:
                erro_refresh = e
                print(f"⚠️ Erro ao renovar token expirado: {e}", flush=True)
                creds = None

        if not creds:
            if _execucao_nao_interativa(nao_interativo) and not forcar_reautenticacao:
                motivo = f" ({erro_refresh})" if erro_refresh is not None else " (ausente ou inválido)"
                print(
                    f"❌ Token OAuth inválido/expirado em '{TOKEN_FILE.name}'{motivo} "
                    "em execução não interativa — abortando sem abrir navegador.",
                    flush=True,
                )
                print(
                    "-> Reautorize manualmente no terminal: "
                    ".\\venv\\Scripts\\python.exe publicar_youtube.py --reautenticar",
                    flush=True,
                )
                print(
                    "-> No Google Cloud Console (OAuth consent screen), altere o app de "
                    "'Testing' para 'In production' para evitar expiração semanal do refresh_token.",
                    flush=True,
                )
                sys.exit(1)

            print("\n🔑 Iniciando autorização OAuth com a conta Google do YouTube...", flush=True)
            print("-> Uma janela do navegador será aberta para você confirmar a permissão.", flush=True)
            flow = google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file(
                str(CLIENT_SECRETS_FILE), SCOPES
            )
            creds = flow.run_local_server(port=0, timeout_seconds=oauth_timeout_seg)
            if not creds:
                print(
                    f"❌ Autorização OAuth não concluída dentro do limite de {oauth_timeout_seg}s.",
                    flush=True,
                )
                sys.exit(1)

        TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
        print("✅ Autenticação realizada e salva em 'token.json'!\n", flush=True)

    http_auth = google_auth_httplib2.AuthorizedHttp(
        creds,
        http=_criar_http_youtube(YOUTUBE_API_HTTP_TIMEOUT_SEG),
    )
    return googleapiclient.discovery.build(
        API_SERVICE_NAME, API_VERSION, http=http_auth
    )


# =====================================================================
# 3. UTILITÁRIOS DE METADADOS E SANITIZAÇÃO
# =====================================================================

MAX_TITLE_CHARS = 100
MAX_DESC_CHARS = 4900
MAX_DESC_BYTES = 4900
MAX_TENTATIVAS_UPLOAD_400 = 2
_CHARS_INVISIVEIS_PROIBIDOS = frozenset({"\ufeff", "\u200b", "\u200c", "\u2060", "\u00ad"})


def eh_tarefa_longo(tarefa: dict[str, Any]) -> bool:
    """Identifica se a tarefa do manifesto representa um vídeo longo 16:9."""
    return tarefa.get("tipo") == "longo" or tarefa.get("modo") == "16x9_longo"


def _remover_controle_e_invisiveis(texto: str, preservar_quebra_tab: bool) -> str:
    """Remove caracteres de controle (Cc) e invisíveis problemáticos, preservando emojis."""
    saida: list[str] = []
    for ch in texto:
        if ch in _CHARS_INVISIVEIS_PROIBIDOS:
            continue
        if preservar_quebra_tab and ch in ("\n", "\t"):
            saida.append(ch)
            continue
        if unicodedata.category(ch) == "Cc":
            continue
        saida.append(ch)
    return "".join(saida)


def _substituir_setas_e_brackets(texto: str) -> str:
    s = (texto or "").replace("-->", "→").replace("->", "→").replace("=>", "→")
    s = s.replace("<--", "←").replace("<-", "←")
    return s.replace("<", "").replace(">", "")


def sanitizar_descricao_youtube(
    texto: str,
    max_chars: int = MAX_DESC_CHARS,
    max_bytes: int = MAX_DESC_BYTES,
) -> str:
    """
    Sanitiza snippet.description para a YouTube Data API v3:
    - Converte setas ASCII (->, -->, =>, <-, <--) em Unicode (→, ←).
    - Remove quaisquer '<' e '>' remanescentes.
    - Remove caracteres de controle e invisíveis (preservando '\\n', '\\t' e emojis).
    - Trunca com segurança abaixo de max_chars e max_bytes UTF-8 (limite API: 5.000).
    """
    s = (texto or "").replace("\r\n", "\n").replace("\r", "\n")
    s = _substituir_setas_e_brackets(s)
    s = _remover_controle_e_invisiveis(s, preservar_quebra_tab=True).strip()

    limite_chars = min(MAX_DESC_CHARS, max_chars, max_bytes)
    if len(s) > limite_chars:
        s = s[: max(0, limite_chars - 3)].rstrip() + "..."

    while len(s.encode("utf-8")) > max_bytes and s:
        base = s[:-3] if s.endswith("...") else s
        if len(base) <= 1:
            s = ""
            break
        s = base[:-1].rstrip() + "..."
    return s


def sanitizar_titulo_youtube(
    texto: str,
    max_chars: int = MAX_TITLE_CHARS,
    preservar_shorts: Optional[bool] = None,
) -> str:
    """
    Sanitiza snippet.title para a YouTube Data API v3:
    - Remove '<', '>' e caracteres de controle/invisíveis.
    - Garante comprimento <= 100 caracteres preservando o sufixo '#Shorts' quando aplicável.
    """
    s = (texto or "").replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    s = _substituir_setas_e_brackets(s)
    s = _remover_controle_e_invisiveis(s, preservar_quebra_tab=False)
    s = re.sub(r"\s+", " ", s).strip()

    tinha_sufixo_shorts = bool(re.search(r"(?i)(?:^|\s)#shorts$", s))
    manter_shorts = (preservar_shorts is True) or (preservar_shorts is None and tinha_sufixo_shorts)

    if manter_shorts:
        base = re.sub(r"(?i)\s*#shorts$", "", s).strip()
        if not base:
            return "Vídeo Política Direta #Shorts"[:max_chars]
        sufixo = " #Shorts"
        if len(base) + len(sufixo) <= max_chars:
            return f"{base}{sufixo}"
        corte = max(0, max_chars - len(sufixo))
        return f"{base[:corte].rstrip()}{sufixo}"

    if not s:
        return "Vídeo Política Direta"[:max_chars]
    return s[:max_chars].rstrip()


def sanitizar_metadados_youtube(
    title: str,
    description: str,
    *,
    max_title_chars: int = MAX_TITLE_CHARS,
    max_desc_chars: int = MAX_DESC_CHARS,
    max_desc_bytes: int = MAX_DESC_BYTES,
    preservar_shorts: Optional[bool] = None,
) -> tuple[str, str]:
    """Centraliza a sanitização obrigatória de título e descrição antes de insert/update na API."""
    titulo_limpo = sanitizar_titulo_youtube(
        title,
        max_chars=max_title_chars,
        preservar_shorts=preservar_shorts,
    )
    desc_limpa = sanitizar_descricao_youtube(
        description,
        max_chars=max_desc_chars,
        max_bytes=max_desc_bytes,
    )
    return titulo_limpo, desc_limpa


def formatar_titulo_video(tarefa: dict[str, Any]) -> str:
    """Formata e sanitiza o título respeitando <= 100 chars e preservando #Shorts em Shorts."""
    t = tarefa.get("title", "Vídeo Política Direta").strip()
    eh_longo = eh_tarefa_longo(tarefa)
    return sanitizar_titulo_youtube(t, max_chars=MAX_TITLE_CHARS, preservar_shorts=not eh_longo)


CTA_TELEGRAM_URL_PADRAO = "https://t.me/promosgeektech"


def obter_cta_telegram_longo() -> str:
    """Retorna o bloco de CTA para Telegram (usado apenas em vídeos longos 16:9)."""
    url = os.getenv("CTA_TELEGRAM_URL", CTA_TELEGRAM_URL_PADRAO).strip()
    if not url:
        return ""
    return f"📲 Ofertas e achados selecionados no nosso Telegram: {url}"


def construir_url_youtube(video_id: str, eh_longo: bool) -> str:
    """Retorna a URL canônica do YouTube diferenciando vídeo longo (watch) e Short."""
    if eh_longo:
        return f"https://youtube.com/watch?v={video_id}"
    return f"https://youtube.com/shorts/{video_id}"


def montar_tags_youtube(tarefa: dict[str, Any]) -> list[str]:
    """Combina tags_seo + hashtags da tarefa respeitando 15 tags e <= 480 chars."""
    eh_longo = eh_tarefa_longo(tarefa)
    tags_seo = list(tarefa.get("tags_seo") or [])
    tags_hash = re.findall(r"#(\w+)", tarefa.get("hashtags", ""))
    tags_padrao = ["PolíticaDireta", "Notícias"] if eh_longo else ["PolíticaDireta", "Shorts"]
    tags_brutas = [
        _remover_controle_e_invisiveis(_substituir_setas_e_brackets(str(tg)), preservar_quebra_tab=False).strip()
        for tg in (tags_seo + tags_hash + tags_padrao)
    ]
    return otimizador_youtube_ptbr.limpar_tags_seo(
        [tg for tg in tags_brutas if tg],
        max_tags=15,
        max_chars_total=480,
    )


def _sanitizar_descricao_youtube(texto: str, max_bytes: int = MAX_DESC_BYTES) -> str:
    """Compatibilidade interna: delega para a função central sanitizar_descricao_youtube."""
    return sanitizar_descricao_youtube(texto, max_chars=MAX_DESC_CHARS, max_bytes=max_bytes)


def formatar_descricao_completa(tarefa: dict[str, Any], tarefas_manifesto: Optional[list[dict[str, Any]]] = None) -> str:
    """Monta a descrição otimizada (yt-seo + capítulos + CTA Telegram só em longos + ponte em Shorts)."""
    eh_longo = eh_tarefa_longo(tarefa)
    partes: list[str] = []

    topo = (tarefa.get("resumo_topo_seo") or "").strip() or (tarefa.get("titulo_capa") or "").strip()
    if topo:
        partes.append(topo)

    if not eh_longo:
        try:
            import ponte_shorts_longos
            lista_ref = tarefas_manifesto if tarefas_manifesto is not None else manifesto.carregar()
            match = ponte_shorts_longos.encontrar_longo_relacionado(tarefa, lista_ref)
            if match and match["longo"].get("youtube_video_id"):
                lid = match["longo"]["youtube_video_id"]
                ltitulo = (match["longo"].get("title") or "Análise completa").strip()[:70]
                partes.append(f"{ponte_shorts_longos.MARCADOR_LINK} {ltitulo} → https://youtu.be/{lid}")
        except Exception:
            pass

    if eh_longo:
        cta = obter_cta_telegram_longo()
        if cta:
            partes.append(cta)
        cap_txt = (tarefa.get("capitulos_texto") or "").strip()
        if cap_txt:
            partes.append(f"📌 CAPÍTULOS:\n{cap_txt}")

    texto_pub = (tarefa.get("texto_publicacao") or "").strip()
    if texto_pub and texto_pub != topo:
        partes.append(texto_pub)

    hashtags = (tarefa.get("hashtags") or "").strip()
    if hashtags:
        tag_final = hashtags if eh_longo else f"{hashtags} #Shorts"
        partes.append(tag_final)
    else:
        tag_padrao = "#PolíticaDireta #Notícias" if eh_longo else "#PolíticaDireta #Shorts"
        partes.append(tag_padrao)

    return _sanitizar_descricao_youtube("\n\n".join(partes))


STATUS_SCAN_EDITADOS = {
    manifesto.STATUS_AGUARDANDO_EDICAO,
    "pronto",
    manifesto.STATUS_PENDENTE,
    manifesto.STATUS_RENDERIZADO,
}


def sincronizar_cortes_editados(
    tarefas: list[dict[str, Any]],
    base_dir: Optional[Path] = None,
    editados_dir: Optional[Path] = None,
    simular: bool = False,
) -> list[dict[str, Any]]:
    """
    Escaneia temp/cortes_editados/ procurando Shorts editados pelo reelv3
    (<id>_reelv3.mp4 ou <id>.mp4) e promove as tarefas elegíveis para editado_pronto.
    """
    base = base_dir if base_dir is not None else BASE_DIR
    dir_editados = editados_dir if editados_dir is not None else (base / "temp" / "cortes_editados")
    if not dir_editados.exists():
        return []

    base_resolvido = base.resolve()
    updates: dict[str, dict[str, Any]] = {}
    atualizadas: list[dict[str, Any]] = []

    for t in tarefas:
        if eh_tarefa_longo(t):
            continue
        status = t.get("status")
        if status not in STATUS_SCAN_EDITADOS:
            continue
        if status == manifesto.STATUS_RENDERIZADO and t.get("editado_reelv3"):
            continue

        tid = t.get("id")
        if not tid:
            continue

        candidatos = [
            dir_editados / f"{tid}_reelv3.mp4",
            dir_editados / f"{tid}.mp4",
        ]
        escolhido: Optional[Path] = None
        for cand in candidatos:
            if cand.exists() and cand.is_file() and cand.stat().st_size > 0:
                escolhido = cand
                break

        if escolhido is None:
            continue

        try:
            caminho_rel = escolhido.resolve().relative_to(base_resolvido).as_posix()
        except ValueError:
            caminho_rel = f"temp/cortes_editados/{escolhido.name}"

        campos = {
            "arquivo_final": caminho_rel,
            "editado_reelv3": True,
            "status": manifesto.STATUS_EDITADO_PRONTO,
        }
        t.update(campos)
        updates[str(tid)] = dict(campos)
        atualizadas.append(t)

    if updates:
        if not simular:
            manifesto.atualizar_campos(updates)
        acao = "detectado(s) (simulação)" if simular else "sincronizado(s)"
        print(f"🎬 {len(updates)} Short(s) editado(s) pelo reelv3 {acao} em '{dir_editados.name}/':")
        for item in atualizadas:
            print(f"   • [{item.get('id')}] -> {item.get('arquivo_final')} (status: {item.get('status')})")

    return atualizadas


def deve_anexar_selo_short(
    tarefa: dict[str, Any],
    forcar_selo_editados: bool = False,
) -> bool:
    """Define se o selo/vinheta 9:16 deve ser anexado ao final do vídeo no upload."""
    if eh_tarefa_longo(tarefa):
        return False
    if bool(tarefa.get("editado_reelv3")) and not forcar_selo_editados:
        return False
    return True


def contar_publicados_no_dia(
    tarefas_manifesto: list[dict[str, Any]],
    data_alvo: date,
) -> tuple[int, int]:
    """Conta (qtd_shorts, qtd_longos) já publicados ou agendados em `data_alvo` (BRT)."""
    shorts_dia = 0
    longos_dia = 0

    for t in tarefas_manifesto:
        if t.get("status") != manifesto.STATUS_PUBLICADO:
            continue

        dt_dia: Optional[date] = None
        agendado_brt = t.get("agendado_para_brt")
        if agendado_brt:
            try:
                dt_dia = datetime.strptime(str(agendado_brt), "%Y-%m-%d %H:%M").date()
            except ValueError:
                pass

        if dt_dia is None:
            agendado_utc = t.get("agendado_para_utc")
            if agendado_utc:
                try:
                    dt_utc = datetime.strptime(str(agendado_utc), "%Y-%m-%dT%H:%M:%SZ")
                    dt_dia = (dt_utc - timedelta(hours=3)).date()
                except ValueError:
                    pass

        if dt_dia is None:
            publicado_em = t.get("publicado_em")
            if publicado_em:
                try:
                    dt_dia = datetime.fromisoformat(str(publicado_em)).date()
                except ValueError:
                    pass

        if dt_dia != data_alvo:
            continue

        if eh_tarefa_longo(t):
            longos_dia += 1
        else:
            shorts_dia += 1

    return shorts_dia, longos_dia


def selecionar_por_cota_diaria(
    renderizadas: list[dict[str, Any]],
    tarefas_manifesto: list[dict[str, Any]],
    grade: list[str],
    agora: datetime,
    offset_dias: int = 0,
    intervalo_min_minutos: int = agendador.INTERVALO_MINIMO_PADRAO_MIN,
    max_shorts_dia: int = 0,
    max_longos_dia: int = 0,
    limite: int = 0,
    agendar: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Seleciona Shorts e Longos respeitando a cota diária e os slots livres do dia alvo."""
    data_alvo = (agora + timedelta(days=offset_dias)).date()
    shorts_dia, longos_dia = contar_publicados_no_dia(tarefas_manifesto, data_alvo)

    longos_disp = [t for t in renderizadas if eh_tarefa_longo(t)]
    shorts_disp = [t for t in renderizadas if not eh_tarefa_longo(t)]

    vagas_shorts = max(0, max_shorts_dia - shorts_dia) if max_shorts_dia > 0 else len(shorts_disp)
    vagas_longos = max(0, max_longos_dia - longos_dia) if max_longos_dia > 0 else len(longos_disp)

    if agendar:
        ocupados = agendador.extrair_slots_ocupados(tarefas_manifesto, agora=agora)
        slots_dia = agendador.slots_livres_no_dia(
            grade=grade,
            ocupados=ocupados,
            data_alvo=data_alvo,
            agora=agora,
            intervalo_min_minutos=intervalo_min_minutos,
        )
        cap_slots = len(slots_dia)
    else:
        cap_slots = vagas_shorts + vagas_longos

    cap = min(cap_slots, limite) if limite > 0 else cap_slots
    meta: dict[str, Any] = {
        "data_alvo": data_alvo,
        "shorts_dia": shorts_dia,
        "longos_dia": longos_dia,
        "vagas_shorts": vagas_shorts,
        "vagas_longos": vagas_longos,
        "slots_livres_dia": cap_slots,
    }

    if cap <= 0 or (vagas_shorts == 0 and vagas_longos == 0):
        return [], meta

    pegos_shorts = shorts_disp[:vagas_shorts]
    pegos_longos = longos_disp[:vagas_longos]

    if shorts_dia > 0 and longos_dia == 0 and pegos_longos:
        ordenados = pegos_longos[:1] + pegos_shorts + pegos_longos[1:]
    else:
        ordenados = pegos_shorts[:1] + pegos_longos[:1] + pegos_shorts[1:] + pegos_longos[1:]

    return ordenados[:cap], meta


def short_editado_valido(
    tarefa: dict[str, Any],
    base_dir: Optional[Path] = None,
    editados_dir: Optional[Path] = None,
) -> bool:
    """
    Valida se uma tarefa elegível pode ser publicada no modo --somente-editados:
    vídeos longos 16:9 passam sempre; Shorts precisam de editado_reelv3=True e
    arquivo válido dentro de temp/cortes_editados/.
    """
    if eh_tarefa_longo(tarefa):
        return True
    if not bool(tarefa.get("editado_reelv3")):
        return False

    arq_val = tarefa.get("arquivo_final")
    if not arq_val:
        return False

    base = base_dir if base_dir is not None else BASE_DIR
    dir_editados = editados_dir if editados_dir is not None else (base / "temp" / "cortes_editados")

    p = Path(arq_val)
    if not p.is_absolute():
        p = base / p

    try:
        if not (p.exists() and p.is_file() and p.stat().st_size > 0):
            return False
        p.resolve().relative_to(dir_editados.resolve())
        return True
    except (OSError, ValueError):
        return False


def localizar_arquivo_video(tarefa: dict[str, Any]) -> Optional[Path]:
    """Localiza o arquivo .mp4 renderizado ou editado correspondente à tarefa."""
    arq_val = tarefa.get("arquivo_final")
    if arq_val:
        p = Path(arq_val)
        candidato = p if p.is_absolute() else (BASE_DIR / p)
        if candidato.exists() and candidato.is_file() and candidato.stat().st_size > 0:
            return candidato

    id_tarefa = tarefa.get("id")
    if id_tarefa and OUTPUT_DIR.exists():
        for p in sorted(OUTPUT_DIR.glob(f"corte_{id_tarefa}_*")):
            if p.suffix.lower() == ".mp4" and p.is_file() and p.stat().st_size > 0:
                return p
    return None


# =====================================================================
# 4. UPLOAD DO VÍDEO NO YOUTUBE
# =====================================================================

def _anexar_selo_youtube_short(caminho_video: Path, id_tarefa: str) -> tuple[Path, bool]:
    """
    Anexa assets/vinheta/selo_9x16.mp4 ao final do Short apenas para o upload do YouTube,
    mantendo o arquivo original em cortes_prontos/ limpo para o Kwai.
    Retorna (caminho_para_upload, eh_temporario).
    """
    selo = BASE_DIR / "assets" / "vinheta" / "selo_9x16.mp4"
    if not selo.exists():
        return caminho_video, False

    temp_dir = BASE_DIR / "temp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    selo_norm = temp_dir / "norm_selo_9x16.mp4"

    if not selo_norm.exists() or selo_norm.stat().st_mtime < selo.stat().st_mtime:
        subprocess.run([
            "ffmpeg", "-y", "-i", str(selo),
            "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,fps=30",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            str(selo_norm),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    short_norm = temp_dir / f"norm_yt_{id_tarefa}.mp4"
    lista_txt = temp_dir / f"concat_yt_{id_tarefa}.txt"
    saida_yt = temp_dir / f"yt_upload_{id_tarefa}.mp4"
    try:
        subprocess.run([
            "ffmpeg", "-y", "-i", str(caminho_video),
            "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,fps=30",
            "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            str(short_norm),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

        lista_txt.write_text(
            f"file '{short_norm.resolve().as_posix()}'\nfile '{selo_norm.resolve().as_posix()}'\n",
            encoding="utf-8",
        )
        subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lista_txt),
            "-c", "copy", "-movflags", "+faststart", str(saida_yt),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    finally:
        for tmp in (short_norm, lista_txt):
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    return saida_yt, True


def validar_upload_local(
    tarefa: dict[str, Any],
    tarefas_manifesto: Optional[list[dict[str, Any]]] = None,
) -> tuple[bool, Optional[str], Optional[dict[str, Any]]]:
    """
    Valida localmente arquivo de vídeo e metadados sanitizados antes de qualquer
    reagendamento ou chamada a videos().insert().
    """
    caminho_video = localizar_arquivo_video(tarefa)
    if not caminho_video or not caminho_video.exists() or not caminho_video.is_file():
        return False, "arquivo de vídeo não encontrado", None
    try:
        if caminho_video.stat().st_size <= 0:
            return False, "arquivo de vídeo vazio (0 bytes)", None
    except OSError as exc:
        return False, f"erro ao acessar arquivo de vídeo: {exc}", None

    eh_longo = eh_tarefa_longo(tarefa)
    titulo_bruto = formatar_titulo_video(tarefa)
    desc_bruta = formatar_descricao_completa(tarefa, tarefas_manifesto=tarefas_manifesto)
    titulo_final, descricao_final = sanitizar_metadados_youtube(
        titulo_bruto,
        desc_bruta,
        preservar_shorts=not eh_longo,
    )

    if not titulo_final or len(titulo_final) > MAX_TITLE_CHARS:
        return False, "título inválido após sanitização", None
    if "<" in titulo_final or ">" in titulo_final:
        return False, "título contém '<' ou '>' após sanitização", None
    if len(descricao_final) > MAX_DESC_CHARS or len(descricao_final.encode("utf-8")) > MAX_DESC_BYTES:
        return False, "descrição excede o limite seguro da API", None
    if "<" in descricao_final or ">" in descricao_final:
        return False, "descrição contém '<' ou '>' após sanitização", None

    tags = montar_tags_youtube(tarefa)
    return True, None, {
        "caminho_video": caminho_video,
        "title": titulo_final,
        "description": descricao_final,
        "tags": tags,
    }


def _extrair_status_e_motivo_http(erro: Exception) -> tuple[int, str]:
    status_http = 0
    try:
        status_http = int(getattr(getattr(erro, "resp", None), "status", 0) or 0)
    except (TypeError, ValueError):
        status_http = 0

    motivo = ""
    raw = getattr(erro, "content", None)
    if raw:
        try:
            texto = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
            dados = json.loads(texto)
            err_obj = dados.get("error") if isinstance(dados, dict) else None
            if isinstance(err_obj, dict):
                erros = err_obj.get("errors") or []
                reasons = [str(item.get("reason")) for item in erros if isinstance(item, dict) and item.get("reason")]
                msg = str(err_obj.get("message") or "").strip()
                if reasons and msg:
                    motivo = f"{', '.join(reasons)}: {msg}"
                elif reasons:
                    motivo = ", ".join(reasons)
                elif msg:
                    motivo = msg
        except Exception:
            motivo = ""

    if not motivo:
        motivo = re.sub(r"\s+", " ", str(erro)).strip()[:300]
    return status_http, motivo or f"HTTP {status_http}"


def registrar_falha_upload_http(
    tarefa: dict[str, Any],
    erro: Exception,
    max_tentativas_400: int = MAX_TENTATIVAS_UPLOAD_400,
) -> dict[str, Any]:
    """
    Circuit-breaker para erros permanentes HTTP 400 na YouTube Data API v3.
    Incrementa tentativas_upload, registra erro_upload_ultimo e marca status='erro_upload'
    ao atingir max_tentativas_400 para evitar loops infinitos.
    """
    status_http, motivo = _extrair_status_e_motivo_http(erro)
    if status_http != 400:
        return {}

    tentativas = int(tarefa.get("tentativas_upload") or 0) + 1
    campos: dict[str, Any] = {
        "tentativas_upload": tentativas,
        "erro_upload_ultimo": f"HTTP 400 ({motivo}) em {manifesto.agora_iso()}",
    }
    if tentativas >= max_tentativas_400:
        campos["status"] = manifesto.STATUS_ERRO_UPLOAD
        campos["motivo_erro"] = f"HTTP 400: {motivo}"

    tarefa.update(campos)
    tid = tarefa.get("id")
    if tid:
        manifesto.atualizar_tarefa(str(tid), campos)

    if campos.get("status") == manifesto.STATUS_ERRO_UPLOAD:
        print(
            f"🛑 Circuit-breaker [{tid}]: {tentativas} falha(s) HTTP 400 consecutiva(s). "
            f"Marcado como status='{manifesto.STATUS_ERRO_UPLOAD}' ({motivo})."
        )
    else:
        print(
            f"⚠️  Falha HTTP 400 [{tid}] ({tentativas}/{max_tentativas_400}): {motivo}. "
            "Registrado em erro_upload_ultimo."
        )
    return campos


def fazer_upload_corte(
    youtube,
    tarefa: dict[str, Any],
    agendar: bool = True,
    privado: bool = False,
    dt_brt: Optional[datetime] = None,
    iso_utc: Optional[str] = None,
    forcar_selo_editados: bool = False,
) -> Optional[str]:
    """
    Envia o corte para o YouTube via API e retorna o ID do vídeo publicado/agendado.
    """
    valido, motivo_invalido, pacote = validar_upload_local(tarefa)
    if not valido or pacote is None:
        print(f"❌ Erro [{tarefa.get('id')}]: Validação local falhou ({motivo_invalido})!")
        return None

    caminho_video: Path = pacote["caminho_video"]
    titulo_final: str = pacote["title"]
    descricao_final: str = pacote["description"]
    tags: list[str] = pacote["tags"]
    eh_longo = eh_tarefa_longo(tarefa)

    body: dict[str, Any] = {
        "snippet": {
            "title": titulo_final,
            "description": descricao_final,
            "tags": tags,
            "categoryId": "25",  # Categoria 25: Notícias e Política (News & Politics)
            "defaultLanguage": "pt",
            "defaultAudioLanguage": "pt",
        },
        "status": {
            "selfDeclaredMadeForKids": False,
        },
    }

    if privado:
        body["status"]["privacyStatus"] = "private"
        print("🔒 Status: Privado (sem agendamento)")
    elif agendar and iso_utc and dt_brt:
        body["status"]["privacyStatus"] = "private"
        body["status"]["publishAt"] = iso_utc
        print(f"📅 Agendando para: {agendador.formatar_data_br(dt_brt)} ({iso_utc})")
    else:
        body["status"]["privacyStatus"] = "public"
        print("📢 Status: Público imediato")

    caminho_upload = caminho_video
    eh_temp_yt = False
    if deve_anexar_selo_short(tarefa, forcar_selo_editados=forcar_selo_editados):
        try:
            caminho_upload, eh_temp_yt = _anexar_selo_youtube_short(caminho_video, tarefa["id"])
            if eh_temp_yt:
                print("✨ Selo 9:16 anexado ao final do Short para o YouTube!")
        except Exception as e:
            print(f"⚠️ Aviso ao anexar selo 9:16 (enviando sem selo): {e}")
            caminho_upload, eh_temp_yt = caminho_video, False
    elif not eh_longo and bool(tarefa.get("editado_reelv3")) and not forcar_selo_editados:
        print("🎬 Short editado pelo reelv3: pulando vinheta/selo 9:16 (upload direto preservando masterização -14 LUFS).")

    print(f"📤 Fazendo upload de '{caminho_upload.name}'...")
    print(f"📌 Título: {titulo_final}")

    try:
        media = MediaFileUpload(
            str(caminho_upload),
            mimetype="video/mp4",
            resumable=True,
            chunksize=1024 * 1024 * 4,  # Chunks de 4MB
        )

        request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
        )

        response = None
        while response is None:
            status, response = request.next_chunk()
            if status:
                progresso = int(status.progress() * 100)
                print(f"   Progresso do envio: {progresso}%", end="\r")
    finally:
        if eh_temp_yt:
            try:
                caminho_upload.unlink(missing_ok=True)
            except OSError:
                pass

    video_id = response.get("id")
    print("\n✅ Upload concluído com sucesso!")
    print(f"🔗 Link: {construir_url_youtube(video_id, eh_longo)}")

    # Upload de Thumbnail se fornecida (para vídeos longos)
    thumb_path_str = tarefa.get("thumbnail_path")
    if thumb_path_str:
        p_thumb = BASE_DIR / thumb_path_str
        if p_thumb.exists():
            print(f"🖼️ Enviando thumbnail personalizada: {p_thumb.name}...")
            try:
                media_thumb = MediaFileUpload(str(p_thumb), mimetype="image/jpeg")
                youtube.thumbnails().set(videoId=video_id, media_body=media_thumb).execute()
                print("✅ Thumbnail definida com sucesso!")
            except Exception as e:
                print(f"⚠️ Erro ao definir thumbnail: {e}")

    print()
    return video_id


def remover_video_youtube(
    youtube_video_id: str,
    motivo: str = "fora_do_nicho_editorial",
    simular: bool = False,
    youtube_service: Any = None,
    registrar_veto: bool = True,
) -> dict[str, Any]:
    """
    Exclui um vídeo enviado ao YouTube via Data API v3, saneia o manifesto
    liberando seu slot agendado e registra o vídeo de origem em videos_vetados.json.
    """
    tarefas = manifesto.carregar()
    alvos = [t for t in tarefas if t.get("youtube_video_id") == youtube_video_id]

    resultado: dict[str, Any] = {
        "video_id": youtube_video_id,
        "api_removido": False,
        "ja_inexistente_api": False,
        "tarefas_atualizadas": [t["id"] for t in alvos if t.get("id")],
        "slots_liberados": [
            t.get("agendado_para_brt") for t in alvos if t.get("agendado_para_brt")
        ],
        "videos_vetados": [],
        "simulado": simular,
    }

    if simular:
        origens = sorted({str(t.get("video_path")) for t in alvos if t.get("video_path")})
        print(f"🧪 [SIMULAÇÃO] Remoção do vídeo YouTube '{youtube_video_id}' ({motivo}):")
        print(f"   • Tarefas no manifesto: {resultado['tarefas_atualizadas'] or ['nenhuma']}")
        print(f"   • Slots liberados     : {resultado['slots_liberados'] or ['nenhum']}")
        print(f"   • Origens a vetar     : {origens or ['nenhuma']}")
        return resultado

    youtube = youtube_service if youtube_service is not None else obter_servico_youtube()
    try:
        youtube.videos().delete(id=youtube_video_id).execute()
        resultado["api_removido"] = True
    except googleapiclient.errors.HttpError as e:
        status_http = getattr(getattr(e, "resp", None), "status", None)
        if status_http == 404 or "videoNotFound" in str(e):
            print(
                f"ℹ️  Vídeo '{youtube_video_id}' já não existe no YouTube (404); "
                "saneando manifesto local e registrando veto."
            )
            resultado["ja_inexistente_api"] = True
        else:
            raise

    removido_em = manifesto.agora_iso()
    updates: dict[str, dict[str, Any]] = {}
    for t in alvos:
        tid = t.get("id")
        if tid:
            updates[str(tid)] = {
                "status": manifesto.STATUS_DESCARTADO,
                "agendado_para_brt": None,
                "agendado_para_utc": None,
                "youtube_video_id": None,
                "youtube_url": None,
                "youtube_video_id_removido": youtube_video_id,
                "removido_youtube_em": removido_em,
                "motivo_remocao_youtube": motivo,
            }
    if updates:
        manifesto.atualizar_campos(updates)

    if registrar_veto:
        vistos_veto: set[str] = set()
        for t in alvos:
            vp = t.get("video_path")
            if not vp:
                continue
            chave = manifesto.chave_video(str(vp))
            if chave in vistos_veto:
                continue
            vistos_veto.add(chave)
            manifesto.registrar_video_vetado(
                str(vp),
                motivo=f"Vídeo removido do YouTube ({youtube_video_id}): {motivo}",
                origem="publicar_youtube",
                nota_afinidade=0,
                categoria_editorial="FORA_DO_NICHO",
            )
            resultado["videos_vetados"].append(chave)

    acao_api = "já inexistente na API (404)" if resultado["ja_inexistente_api"] else "excluído no YouTube"
    print(f"🗑️  Vídeo '{youtube_video_id}' {acao_api}.")
    print(
        f"   • Tarefas saneadas: {resultado['tarefas_atualizadas'] or ['nenhuma']} | "
        f"Slots liberados: {resultado['slots_liberados'] or ['nenhum']} | "
        f"Vetos: {resultado['videos_vetados'] or ['nenhum']}"
    )
    return resultado


def _aplicar_substituicoes(texto: str, substituicoes: list[tuple[str, str]]) -> str:
    resultado = texto
    for antigo, novo in substituicoes:
        if antigo:
            resultado = resultado.replace(antigo, novo)
    return resultado


def corrigir_metadados_video_youtube(
    youtube_video_id: str,
    substituicoes: list[tuple[str, str]],
    simular: bool = False,
    youtube_service: Any = None,
) -> dict[str, Any]:
    """
    Atualiza título e descrição de um vídeo já publicado no YouTube via videos.update
    (preservando categoryId, tags e idiomas) e sincroniza o manifesto local.
    """
    if not substituicoes:
        raise ValueError("Informe ao menos uma substituição no formato 'DE=PARA'.")

    tarefas = manifesto.carregar()
    alvos = [t for t in tarefas if t.get("youtube_video_id") == youtube_video_id]

    youtube = youtube_service
    if youtube is None and not simular:
        youtube = obter_servico_youtube()

    snippet_atual: dict[str, Any] = {}
    if youtube is not None:
        resp_list = youtube.videos().list(part="snippet", id=youtube_video_id).execute()
        items = resp_list.get("items") or []
        if not items:
            raise ValueError(f"Vídeo '{youtube_video_id}' não encontrado na API do YouTube.")
        snippet_atual = dict(items[0].get("snippet") or {})
    elif alvos:
        t0 = alvos[0]
        snippet_atual = {
            "title": formatar_titulo_video(t0),
            "description": formatar_descricao_completa(t0, tarefas_manifesto=tarefas),
            "categoryId": "25",
            "tags": montar_tags_youtube(t0),
        }
    else:
        raise ValueError(f"Vídeo '{youtube_video_id}' não encontrado no manifesto nem na API.")

    titulo_antigo = str(snippet_atual.get("title") or "")
    desc_antiga = str(snippet_atual.get("description") or "")
    titulo_novo, desc_nova = sanitizar_metadados_youtube(
        _aplicar_substituicoes(titulo_antigo, substituicoes),
        _aplicar_substituicoes(desc_antiga, substituicoes),
    )

    alterou_api = (titulo_novo != titulo_antigo) or (desc_nova != desc_antiga)
    resultado: dict[str, Any] = {
        "video_id": youtube_video_id,
        "titulo_antigo": titulo_antigo,
        "titulo_novo": titulo_novo,
        "alterou_api": alterou_api,
        "api_atualizado": False,
        "tarefas_atualizadas": [],
        "simulado": simular,
    }

    print(f"🛠️  Correção de metadados [{youtube_video_id}]:")
    print(f"   • Título antes : {titulo_antigo}")
    print(f"   • Título depois: {titulo_novo}")
    if desc_nova != desc_antiga:
        print("   • Descrição    : alterada pelas substituições informadas")
    else:
        print("   • Descrição    : sem alterações")

    if simular:
        print("🧪 [SIMULAÇÃO] Nenhuma alteração enviada à API do YouTube ou ao manifesto.")
        return resultado

    if alterou_api:
        if youtube is None:
            youtube = obter_servico_youtube()
        snippet_update = dict(snippet_atual)
        snippet_update["title"] = titulo_novo
        snippet_update["description"] = desc_nova
        youtube.videos().update(
            part="snippet",
            body={"id": youtube_video_id, "snippet": snippet_update},
        ).execute()
        resultado["api_atualizado"] = True
        print("✅ Metadados atualizados no YouTube via videos.update!")
    else:
        print("ℹ️  Nenhuma diferença encontrada no título/descrição do YouTube.")

    updates: dict[str, dict[str, Any]] = {}
    for t in alvos:
        tid = t.get("id")
        if not tid:
            continue
        campos: dict[str, Any] = {}
        for chave_campo in ("title", "texto_publicacao", "resumo_topo_seo", "titulo_capa"):
            val = t.get(chave_campo)
            if isinstance(val, str) and val:
                novo_val = _aplicar_substituicoes(val, substituicoes)
                if novo_val != val:
                    campos[chave_campo] = novo_val
        if isinstance(t.get("tags_seo"), list):
            novas_tags = [_aplicar_substituicoes(str(tg), substituicoes) for tg in t["tags_seo"]]
            if novas_tags != t["tags_seo"]:
                campos["tags_seo"] = novas_tags
        if campos:
            updates[str(tid)] = campos

    if updates:
        manifesto.atualizar_campos(updates)
        resultado["tarefas_atualizadas"] = list(updates.keys())
        print(f"📦 Manifesto sincronizado para: {', '.join(resultado['tarefas_atualizadas'])}")

    return resultado


# =====================================================================
# 5. FLUXO PRINCIPAL
# =====================================================================

def main() -> None:
    _configurar_stdout_line_buffered()
    parser = argparse.ArgumentParser(
        description="Publica/Agenda cortes renderizados no YouTube sem colisões de horário."
    )
    parser.add_argument(
        "--id",
        action="append",
        dest="ids",
        help="Publica apenas este ID do manifesto (pode repetir: --id A_1 --id A_2).",
    )
    parser.add_argument(
        "--todos",
        action="store_true",
        help="Publica automaticamente todos os cortes renderizados pendentes sem perguntar.",
    )
    parser.add_argument(
        "--por-dia",
        type=int,
        default=6,
        help="Quantidade de Shorts por dia na grade automática (1 a 6; padrão: 6).",
    )
    parser.add_argument(
        "--slots",
        type=str,
        default=None,
        help="Horários customizados em BRT separados por vírgula (ex: '09:00,13:00,18:00,21:00').",
    )
    parser.add_argument(
        "--limite",
        type=int,
        default=0,
        help="Limite máximo de vídeos enviados nesta execução (ex: --limite 6 para respeitar cota diária).",
    )
    parser.add_argument(
        "--intervalo-min",
        type=int,
        default=agendador.INTERVALO_MINIMO_PADRAO_MIN,
        help="Intervalo mínimo em minutos entre quaisquer dois Shorts (padrão: 120 min).",
    )
    parser.add_argument(
        "--sem-intercalar",
        action="store_true",
        help="Desativa o Round-Robin por vídeo de origem.",
    )
    parser.add_argument(
        "--privado",
        action="store_true",
        help="Sobe como privado sem data de agendamento.",
    )
    parser.add_argument(
        "--imediato",
        action="store_true",
        help="Publica como público imediatamente (sem agendar).",
    )
    parser.add_argument(
        "--amanha",
        action="store_true",
        help="Começa a preencher slots apenas a partir de amanhã.",
    )
    parser.add_argument(
        "--simular",
        "--dry-run",
        dest="simular",
        action="store_true",
        help="Simula e exibe o calendário de agendamento sem fazer upload nem alterar o manifesto.",
    )
    parser.add_argument(
        "--agenda",
        action="store_true",
        help="Exibe os cortes futuros já agendados no manifesto e encerra.",
    )
    parser.add_argument(
        "--sem-reorganizar",
        action="store_true",
        help="Desativa a verificação e reagendamento inteligente de cortes quentes no YouTube.",
    )
    parser.add_argument(
        "--permitir-reagendamento",
        action="store_true",
        help="Habilita explicitamente a reorganização automática de grade via videos().update() (desativada por padrão).",
    )
    parser.add_argument(
        "--min-afinidade",
        type=int,
        default=85,
        help="Nota mínima de afinidade editorial (0-100) para publicar no YouTube (padrão: 85).",
    )
    parser.add_argument(
        "--max-idade-dias",
        type=int,
        default=5,
        help="Expira cortes renderizados mais antigos que N dias para não perder timing (padrão: 5; 0 desativa).",
    )
    parser.add_argument(
        "--remover-video",
        type=str,
        default=None,
        help="Remove um vídeo (por YouTube video ID) via API, libera o slot no manifesto e registra veto.",
    )
    parser.add_argument(
        "--motivo-remocao",
        type=str,
        default="fora_do_nicho_editorial",
        help="Motivo registrado ao remover um vídeo com --remover-video.",
    )
    parser.add_argument(
        "--corrigir-metadados",
        type=str,
        default=None,
        help="Atualiza título/descrição de um vídeo já enviado no YouTube via videos.update.",
    )
    parser.add_argument(
        "--substituir",
        action="append",
        dest="substituicoes",
        default=[],
        help="Par 'DE=PARA' para aplicar em --corrigir-metadados (pode repetir).",
    )
    parser.add_argument(
        "--somente-editados",
        action="store_true",
        help="Publica Shorts apenas a partir de temp/cortes_editados/ (vídeos longos 16:9 continuam publicando normalmente).",
    )
    parser.add_argument(
        "--sem-longos",
        action="store_true",
        help="Ignora itens tipo=='longo' / modo=='16x9_longo' (publica apenas Shorts).",
    )
    parser.add_argument(
        "--forcar-selo-editados",
        action="store_true",
        help="Sobrescreve o upload direto e anexa o selo 9:16 mesmo em Shorts editados pelo reelv3.",
    )
    parser.add_argument(
        "--max-shorts-dia",
        type=int,
        default=0,
        help="Cota máxima diária de Shorts (0 desativa).",
    )
    parser.add_argument(
        "--max-longos-dia",
        type=int,
        default=0,
        help="Cota máxima diária de vídeos longos 16:9 (0 desativa).",
    )
    parser.add_argument(
        "--nao-interativo",
        action="store_true",
        help="Falha imediatamente se o token OAuth estiver expirado/inválido, sem abrir navegador.",
    )
    parser.add_argument(
        "--reautenticar",
        action="store_true",
        help="Força nova autorização OAuth no navegador, salva token.json e encerra sem publicar.",
    )

    args = parser.parse_args()

    if args.reautenticar:
        obter_servico_youtube(nao_interativo=False, forcar_reautenticacao=True)
        print("✅ Reautenticação concluída. Nenhum vídeo foi publicado.", flush=True)
        sys.exit(0)

    # 1. Carrega manifesto
    try:
        tarefas = manifesto.carregar()
    except Exception as e:
        print(f"❌ Erro ao ler manifesto: {e}")
        sys.exit(1)

    if args.agenda:
        agendador.imprimir_agenda_atual(tarefas)
        sys.exit(0)

    if args.remover_video:
        remover_video_youtube(
            youtube_video_id=args.remover_video.strip(),
            motivo=args.motivo_remocao,
            simular=args.simular,
        )
        sys.exit(0)

    if args.corrigir_metadados:
        pares: list[tuple[str, str]] = []
        for item in args.substituicoes:
            if "=" not in item:
                print(f"❌ Formato inválido em --substituir '{item}'. Use 'DE=PARA'.")
                sys.exit(1)
            de, para = item.split("=", 1)
            pares.append((de, para))
        corrigir_metadados_video_youtube(
            youtube_video_id=args.corrigir_metadados.strip(),
            substituicoes=pares,
            simular=args.simular,
        )
        sys.exit(0)

    # Valida grade de horários antes de qualquer ação
    try:
        grade = agendador.obter_grade_horarios(por_dia=args.por_dia, slots_custom=args.slots)
    except ValueError as e:
        print(f"❌ Configuração de grade inválida: {e}")
        sys.exit(1)

    # 2. Sincroniza Shorts editados em temp/cortes_editados/ e filtra tarefas elegíveis
    sincronizar_cortes_editados(tarefas, simular=args.simular)

    status_publicaveis = {manifesto.STATUS_RENDERIZADO, manifesto.STATUS_EDITADO_PRONTO}
    todas_renderizadas = [
        t for t in tarefas
        if t.get("status") in status_publicaveis
    ]
    renderizadas_com_arquivo = [t for t in todas_renderizadas if localizar_arquivo_video(t) is not None]
    fantasmas = len(todas_renderizadas) - len(renderizadas_com_arquivo)
    if fantasmas > 0:
        print(f"ℹ️  Ignorando {fantasmas} corte(s) com status publicável cujo arquivo .mp4 não existe mais.")

    # Validade de timing (TTL): arquiva cortes velhos para não publicar notícia fora de hora
    agora_dt = datetime.now()

    def _idade_horas(tarefa: dict[str, Any]) -> float:
        criado = tarefa.get("criado_em")
        if not criado:
            return 0.0
        try:
            dt = datetime.fromisoformat(str(criado))
            return max(0.0, (agora_dt - dt).total_seconds() / 3600.0)
        except ValueError:
            return 0.0

    expirados_ids: list[str] = []
    if args.max_idade_dias > 0 and not args.ids:
        limite_h = args.max_idade_dias * 24.0
        for t in tarefas:
            if t.get("status") == manifesto.STATUS_AGUARDANDO_EDICAO and _idade_horas(t) > limite_h:
                tid = t.get("id")
                if tid:
                    expirados_ids.append(str(tid))
                if not args.simular:
                    t["status"] = manifesto.STATUS_EXPIRADO

        ativos_timing = []
        for t in renderizadas_com_arquivo:
            if _idade_horas(t) > limite_h:
                expirados_ids.append(t["id"])
                if not args.simular:
                    t["status"] = manifesto.STATUS_EXPIRADO
            else:
                ativos_timing.append(t)
        if expirados_ids:
            if not args.simular:
                manifesto.atualizar_campos({tid: {"status": manifesto.STATUS_EXPIRADO} for tid in expirados_ids})
            acao_ttl = "expirariam" if args.simular else "expirado(s) e arquivado(s)"
            print(f"⏳ Timing TTL ({args.max_idade_dias}d): {len(expirados_ids)} corte(s) antigo(s) {acao_ttl} ({manifesto.STATUS_EXPIRADO}).")
        renderizadas_com_arquivo = ativos_timing

    if args.somente_editados:
        antes_editados = len(renderizadas_com_arquivo)
        renderizadas_com_arquivo = [t for t in renderizadas_com_arquivo if short_editado_valido(t)]
        ignorados_nao_editados = antes_editados - len(renderizadas_com_arquivo)
        if ignorados_nao_editados > 0:
            print(
                f"🎬 Modo --somente-editados: {ignorados_nao_editados} Short(s) bruto(s) "
                "aguardando edição em temp/cortes_editados/ ignorado(s)."
            )

    if args.sem_longos:
        antes_longos = len(renderizadas_com_arquivo)
        renderizadas_com_arquivo = [t for t in renderizadas_com_arquivo if not eh_tarefa_longo(t)]
        ignorados_longos = antes_longos - len(renderizadas_com_arquivo)
        if ignorados_longos > 0:
            print(f"🎯 Modo --sem-longos: {ignorados_longos} vídeo(s) longo(s) 16:9 ignorado(s).")

    # Portão editorial antes da publicação (bloqueia cortes com baixa afinidade ou FORA_DO_NICHO)
    def _passa_afinidade_yt(tarefa: dict[str, Any]) -> bool:
        if args.ids:
            return True  # Seleção explícita por --id sempre respeita o comando manual
        if tarefa.get("categoria_editorial") == "FORA_DO_NICHO":
            return False
        nota = tarefa.get("nota_afinidade")
        if nota is None:
            return True  # Cortes legados (anteriores ao portão editorial) seguem liberados
        return int(nota) >= args.min_afinidade

    renderizadas = [t for t in renderizadas_com_arquivo if _passa_afinidade_yt(t)]
    barrados_afinidade = len(renderizadas_com_arquivo) - len(renderizadas)
    if barrados_afinidade > 0:
        print(f"🛡️  Portão editorial: {barrados_afinidade} corte(s) retido(s) por afinidade < {args.min_afinidade}/100.")

    # Prioriza via Ponderador Dinâmico (Afinidade 35% + Urgência/Temperatura 25% + Frescor 25% + Packaging 15%)
    renderizadas = ponderador_fila.rankear_tarefas(renderizadas, agora=agora_dt)

    if not renderizadas:
        if args.somente_editados:
            print("⚠️ Nenhum Short editado em 'temp/cortes_editados/' ou vídeo longo elegível encontrado!")
            print("-> Edite os Shorts via reelv3 e salve em temp/cortes_editados/<id>_reelv3.mp4 (ou <id>.mp4).")
        else:
            print("⚠️ Nenhum corte elegível com status 'renderizado' ou 'editado_pronto' encontrado no manifesto!")
            print("-> Execute primeiro: python cortes.py para gerar os arquivos de vídeo.")
        sys.exit(0)

    if args.ids:
        por_id = {t["id"]: t for t in renderizadas}
        selecionadas = [por_id[i] for i in args.ids if i in por_id]
        if not selecionadas:
            print(f"❌ Nenhum corte renderizado encontrado para os IDs informados: {args.ids}")
            sys.exit(1)
    elif args.todos or args.simular:
        cota_diaria_ativa = args.max_shorts_dia > 0 or args.max_longos_dia > 0
        if cota_diaria_ativa:
            offset_dias_sel = 1 if args.amanha else 0
            agendar_sel = not args.imediato and not args.privado
            candidatas_validas: list[dict[str, Any]] = []
            for item in renderizadas:
                valido, motivo_val, _ = validar_upload_local(item, tarefas_manifesto=tarefas)
                if not valido:
                    print(f"❌ Ignorando [{item.get('id')}] na pré-validação local: {motivo_val}")
                    continue
                candidatas_validas.append(item)
            selecionadas, meta_cota = selecionar_por_cota_diaria(
                renderizadas=candidatas_validas,
                tarefas_manifesto=tarefas,
                grade=grade,
                agora=agora_dt,
                offset_dias=offset_dias_sel,
                intervalo_min_minutos=args.intervalo_min,
                max_shorts_dia=args.max_shorts_dia,
                max_longos_dia=args.max_longos_dia,
                limite=args.limite,
                agendar=agendar_sel,
            )
            print(
                f"📊 Cota diária ({meta_cota['data_alvo'].strftime('%d/%m/%Y')}): "
                f"Shorts {meta_cota['shorts_dia']}/{args.max_shorts_dia} | "
                f"Longos {meta_cota['longos_dia']}/{args.max_longos_dia} | "
                f"Slots livres: {meta_cota['slots_livres_dia']}"
            )
            if not selecionadas:
                if meta_cota["slots_livres_dia"] <= 0:
                    print("ℹ️  Sem slots livres no dia alvo para agendar novas publicações.")
                else:
                    print("ℹ️  Cota diária atingida (ou sem conteúdo elegível para as vagas restantes).")
                sys.exit(0)
        elif args.limite and args.limite >= 2:
            longos_disp = [t for t in renderizadas if eh_tarefa_longo(t)]
            shorts_disp = [t for t in renderizadas if not eh_tarefa_longo(t)]
            if longos_disp:
                selecionadas = longos_disp[:1] + shorts_disp[: args.limite - 1]
            else:
                selecionadas = renderizadas[: args.limite]
        elif args.limite and args.limite > 0:
            selecionadas = renderizadas[: args.limite]
        else:
            selecionadas = renderizadas
    else:
        print("===================================================")
        print("       CORTES PRONTOS PARA POSTAR NO YOUTUBE       ")
        print("===================================================")
        for idx, t in enumerate(renderizadas, start=1):
            afin_txt = f" | afin {t['nota_afinidade']}/100" if t.get("nota_afinidade") is not None else ""
            cat_txt = f" [{t['categoria_editorial']}]" if t.get("categoria_editorial") else ""
            print(f"[{idx}] {t['id']} ({t.get('horario_sugerido', '11:30')}{afin_txt}){cat_txt}: {t['title']}")
        print("===================================================")
        print(f"Grade ativa ({len(grade)}/dia): {', '.join(grade)} | Respiro mínimo: {args.intervalo_min} min")
        print("Opções:")
        print(" - Digite o número do corte (ou vários, ex: 1,2,3)")
        print(" - Pressione ENTER para agendar TODOS na fila sem colisões")
        print("===================================================")

        escolha = input("Sua escolha: ").strip()
        if not escolha:
            selecionadas = renderizadas
        else:
            selecionadas = []
            for p in escolha.split(","):
                p = p.strip()
                if p.isdigit() and 1 <= int(p) <= len(renderizadas):
                    selecionadas.append(renderizadas[int(p) - 1])
        if args.limite and args.limite > 0:
            selecionadas = selecionadas[: args.limite]

    if not selecionadas:
        print("Nenhum corte selecionado.")
        sys.exit(0)

    # Validação local obrigatória de arquivos e metadados antes de qualquer reagendamento ou upload
    selecionadas_validas: list[dict[str, Any]] = []
    for item in selecionadas:
        valido, motivo_val, _ = validar_upload_local(item, tarefas_manifesto=tarefas)
        if not valido:
            print(f"❌ Ignorando [{item.get('id')}] na pré-validação local: {motivo_val}")
            continue
        selecionadas_validas.append(item)

    selecionadas = selecionadas_validas
    if not selecionadas:
        print("⚠️ Nenhum corte válido após validação local de arquivos e metadados.")
        sys.exit(0)

    offset_dias = 1 if args.amanha else 0
    agendar = not args.imediato and not args.privado

    slots_reservados: dict[str, datetime] = {}
    slots_ocupados_extra: list[datetime] = []
    slots_liberados: list[datetime] = []

    # Reorganiza slots no YouTube apenas quando --permitir-reagendamento for explicitamente ativado
    if agendar and args.permitir_reagendamento and not args.sem_reorganizar and not args.ids:
        try:
            import reagendador_youtube
            remanejamentos = reagendador_youtube.reorganizar_grade_youtube(
                tarefas_manifesto=tarefas,
                cortes_novos_renderizados=selecionadas,
                simular=args.simular,
                agora=agora_dt,
                por_dia=args.por_dia,
                slots_custom=args.slots,
                intervalo_min_minutos=args.intervalo_min,
                validador_novo=lambda item: validar_upload_local(item, tarefas_manifesto=tarefas)[:2],
            )
            chave_ok = "simulado" if args.simular else "executado"
            for r in remanejamentos:
                if not r.get(chave_ok):
                    continue
                c_novo_id = r["corte_novo"].get("id")
                if c_novo_id and r.get("slot_alvo_brt"):
                    slots_reservados[c_novo_id] = r["slot_alvo_brt"]
                    slots_liberados.append(r["slot_alvo_brt"])
                if r.get("novo_slot_antigo_brt"):
                    slots_ocupados_extra.append(r["novo_slot_antigo_brt"])

            if not args.simular and any(r.get("executado") for r in remanejamentos):
                # Recarrega o manifesto após os updates atômicos para garantir 100% de sincronia
                tarefas = manifesto.carregar()
                slots_ocupados_extra = []
                slots_liberados = []
        except Exception as e:
            print(f"⚠️ Aviso ao verificar reorganização de grade: {e}")

    # 3. Planeja a agenda sem colisões
    if agendar:
        plano = agendador.planejar_agenda(
            tarefas_manifesto=tarefas,
            tarefas_selecionadas=selecionadas,
            por_dia=args.por_dia,
            slots_custom=args.slots,
            offset_dias=offset_dias,
            intervalo_min_minutos=args.intervalo_min,
            intercalar=not args.sem_intercalar,
            agora=agora_dt,
            slots_reservados=slots_reservados,
            slots_ocupados_extra=slots_ocupados_extra,
            slots_liberados=slots_liberados,
            usar_afinidade_horario=False if (args.max_shorts_dia > 0 or args.max_longos_dia > 0) else None,
        )
        if args.limite and args.limite > 0:
            plano = plano[:args.limite]

        ocupados_validacao = agendador.extrair_slots_ocupados(tarefas, agora=agora_dt)
        if slots_ocupados_extra:
            ocupados_validacao.extend(slots_ocupados_extra)
        conflitos = agendador.validar_plano_sem_colisoes(
            plano,
            ocupados_base=ocupados_validacao,
            intervalo_min_minutos=args.intervalo_min,
            slots_liberados=slots_liberados,
        )
        if conflitos:
            print("❌ Conflito detectado no planejamento da agenda! Abortando por segurança:")
            for c in conflitos:
                print(f"   • {c}")
            sys.exit(1)

        agendador.imprimir_plano_agenda(
            plano,
            titulo=f"CALENDÁRIO PLANEJADO ({len(grade)}/DIA: {', '.join(grade)} | MÍN. {args.intervalo_min}m)",
        )
    else:
        itens_envio = selecionadas[:args.limite] if (args.limite and args.limite > 0) else selecionadas
        plano = [(t, None, None) for t in itens_envio]

    if args.simular:
        print("\n🎬 Resumo do modo de upload por item (simulação):")
        for tarefa, dt_brt, _ in plano:
            arq = localizar_arquivo_video(tarefa)
            nome_arq = arq.name if arq else "(não encontrado)"
            if eh_tarefa_longo(tarefa):
                modo_label = "[LONGO 16:9]"
            elif deve_anexar_selo_short(tarefa, forcar_selo_editados=args.forcar_selo_editados):
                modo_label = "[COM SELO 9:16]"
            else:
                modo_label = "[DIRETO reelv3 - sem selo]"
            slot_txt = f" | {agendador.formatar_data_br(dt_brt)}" if dt_brt else ""
            print(f"   • {tarefa['id']} {modo_label} -> {nome_arq}{slot_txt}")
        print("🧪 Modo --simular ativo: nenhum upload foi realizado e o manifesto não foi alterado.")
        sys.exit(0)

    if not args.todos and not args.ids:
        confirma = input(f"Confirmar o envio de {len(plano)} corte(s) acima para o YouTube? [S/n]: ").strip().lower()
        if confirma not in ["", "s", "sim"]:
            print("Operação cancelada.")
            sys.exit(0)

    # 4. Conecta à API do YouTube e executa os envios
    youtube = obter_servico_youtube(
        nao_interativo=True if args.nao_interativo else None
    )
    publicados_com_sucesso = 0

    print(f"\n🚀 Iniciando upload de {len(plano)} corte(s)...\n")

    for tarefa, dt_brt, iso_utc in plano:
        try:
            video_id = fazer_upload_corte(
                youtube,
                tarefa,
                agendar=agendar,
                privado=args.privado,
                dt_brt=dt_brt,
                iso_utc=iso_utc,
                forcar_selo_editados=args.forcar_selo_editados,
            )
        except googleapiclient.errors.HttpError as e:
            erro_str = str(e)
            if "quotaExceeded" in erro_str or "uploadLimitExceeded" in erro_str:
                print("\n⚠️ LIMITE DIÁRIO DA API DO YOUTUBE ATINGIDO!")
                print(
                    f"-> {publicados_com_sucesso} corte(s) já foram salvos e agendados com sucesso."
                )
                print(
                    "-> Os cortes restantes continuam como 'renderizado' no manifesto e serão "
                    "agendados a partir do próximo slot livre quando você rodar novamente amanhã."
                )
                break
            print(f"❌ Erro HTTP da API do YouTube em [{tarefa['id']}]: {e}")
            registrar_falha_upload_http(tarefa, e)
            continue
        except Exception as e:
            print(f"❌ Erro inesperado ao enviar [{tarefa['id']}]: {e}")
            continue

        if video_id:
            eh_longo_item = eh_tarefa_longo(tarefa)
            campos_yt: dict[str, Any] = {
                "status": manifesto.STATUS_PUBLICADO,
                "youtube_video_id": video_id,
                "youtube_url": construir_url_youtube(video_id, eh_longo_item),
                "publicado_em": manifesto.agora_iso(),
            }
            if agendar and dt_brt and iso_utc:
                campos_yt["agendado_para_brt"] = dt_brt.strftime("%Y-%m-%d %H:%M")
                campos_yt["agendado_para_utc"] = iso_utc
            tarefa.update(campos_yt)
            manifesto.atualizar_tarefa(tarefa["id"], campos_yt)
            publicados_com_sucesso += 1

            # Pausa de 3 segundos entre chamadas de API por cortesia
            time.sleep(3)

    print("===================================================")
    print(f"🏁 Processo finalizado! {publicados_com_sucesso} vídeo(s) enviado(s) ao YouTube.")
    print("📦 Manifesto atualizado com status 'publicado' e horários sem colisão.")
    print("===================================================")


if __name__ == "__main__":
    main()
