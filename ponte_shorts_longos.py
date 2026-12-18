"""
Ponte Shorts -> Longos e Radar de Demanda -- Canal Politica Direta.

Conecta Shorts de alto desempenho (top 10% dos ultimos 7 dias) a videos longos
16:9 do mesmo tema politico, aplicando link na primeira linha da descricao,
organizando playlists por categoria editorial e gerando checklist diario
para o botao nativo 'Video relacionado' no YouTube Studio.

Tambem gera o radar de demanda (temp/demanda_longos.json) para priorizar a
producao de longos nos temas que ja provaram tracao nos Shorts, com resgate
opcional do video fonte via yt-dlp (maximo 1 por execucao).
"""

import argparse
import json
import math
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import yt_dlp
from googleapiclient.errors import HttpError

import manifesto
from curadoria_longos import DURACAO_MINIMA_LONGO_SEG
from publicar_youtube import sanitizar_descricao_youtube, sanitizar_metadados_youtube

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
DEMANDA_FILE = TEMP_DIR / "demanda_longos.json"
PLAYLISTS_FILE = TEMP_DIR / "playlists_categorias.json"
CHECKLIST_FILE = OUTPUT_DIR / "ponte_shorts_longos.md"

PERCENTIL_QUENTE = 0.90
JANELA_DIAS_QUENTE = 7
JANELA_PROTECAO_HORAS = 48
PISO_MINIMO_VIEWS_QUENTE = 50
MAX_OPS_POR_EXECUCAO = 3
MAX_CHAR_DESCRICAO = 5000
MARCADOR_LINK = "▶️ ANÁLISE COMPLETA:"

NOMES_PLAYLISTS_CATEGORIA = {
    "UTILIDADE_PUBLICA": "Análises Completas — Utilidade Pública e Direitos",
    "ECONOMIA_BOLSO": "Análises Completas — Economia e Bolso do Cidadão",
    "POLITICA_BRASILIA": "Análises Completas — Bastidores de Brasília",
    "DIREITOS_SOCIAIS": "Análises Completas — Direitos Sociais",
    "GEOPOLITICA_BRASIL": "Análises Completas — Geopolítica e Brasil",
}


def _normalizar_texto(texto: str) -> str:
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFKD", texto or "")
        if not unicodedata.combining(c)
    )
    return re.sub(r"[^a-z0-9\s]", " ", sem_acento.lower()).strip()


def _parsear_dt(dt_str: Any) -> Optional[datetime]:
    if not dt_str:
        return None
    s = str(dt_str).strip().replace(".000Z", "Z")
    try:
        if s.endswith("Z"):
            return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        try:
            return datetime.strptime(s, "%Y-%m-%d %H:%M")
        except ValueError:
            return None


def _eh_video_publico_agora(tarefa: dict[str, Any], agora_utc: Optional[datetime] = None) -> bool:
    if tarefa.get("status") != manifesto.STATUS_PUBLICADO:
        return False
    if not tarefa.get("youtube_video_id"):
        return False
    if agora_utc is None:
        agora_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    for campo in ("agendado_para_utc", "publishAt"):
        dt = _parsear_dt(tarefa.get(campo))
        if dt is not None:
            return dt <= agora_utc

    dt_brt = _parsear_dt(tarefa.get("agendado_para_brt"))
    if dt_brt is not None:
        return (dt_brt + timedelta(hours=3)) <= agora_utc

    return True


def _data_publicacao_utc(tarefa: dict[str, Any]) -> Optional[datetime]:
    """Retorna a data/hora de publicação real do Short em UTC (naive)."""
    for campo in ("agendado_para_utc", "publishAt"):
        dt = _parsear_dt(tarefa.get(campo))
        if dt is not None:
            return dt

    dt_brt = _parsear_dt(tarefa.get("agendado_para_brt"))
    if dt_brt is not None:
        return dt_brt + timedelta(hours=3)

    for campo in ("publicado_em", "criado_em"):
        val = tarefa.get(campo)
        if not val:
            continue
        s = str(val).strip()
        dt = _parsear_dt(s)
        if dt is not None:
            if not s.endswith("Z") and "+" not in s and "-" not in s[10:]:
                return dt + timedelta(hours=3)
            return dt
    return None


def short_em_janela_protecao(
    tarefa: dict[str, Any],
    agora_utc: Optional[datetime] = None,
    janela_horas: float = JANELA_PROTECAO_HORAS,
) -> tuple[bool, Optional[float]]:
    """
    Indica se o Short ainda está na janela inicial de proteção (< 48h da publicação),
    período em que mutações via videos().update() devem ser evitadas.
    """
    if janela_horas <= 0:
        return False, None
    agora_ref = agora_utc or datetime.now(timezone.utc).replace(tzinfo=None)
    dt_pub = _data_publicacao_utc(tarefa)
    if dt_pub is None:
        return False, None
    idade_horas = (agora_ref - dt_pub).total_seconds() / 3600.0
    return idade_horas < janela_horas, idade_horas


def selecionar_shorts_quentes(
    tarefas: list[dict[str, Any]],
    agora: Optional[datetime] = None,
    janela_dias: int = JANELA_DIAS_QUENTE,
    percentil: float = PERCENTIL_QUENTE,
    piso_minimo_views: int = PISO_MINIMO_VIEWS_QUENTE,
) -> list[dict[str, Any]]:
    """
    Seleciona Shorts publicados dentro da janela de `janela_dias` que estao
    entre os top (1 - percentil) em visualizacoes (ex: top 10%).
    """
    agora_utc = agora or datetime.now(timezone.utc).replace(tzinfo=None)
    limite_dt = agora_utc - timedelta(days=janela_dias)

    elegiveis: list[dict[str, Any]] = []
    for t in tarefas:
        if t.get("tipo") == "longo":
            continue
        if t.get("categoria_editorial") == "FORA_DO_NICHO":
            continue
        if not _eh_video_publico_agora(t, agora_utc=agora_utc):
            continue
        dt_ref = _data_referencia_tarefa(t)
        if dt_ref is not None and dt_ref < limite_dt:
            continue
        views = int((t.get("metricas_yt") or {}).get("views") or 0)
        if views < piso_minimo_views:
            continue
        elegiveis.append(t)

    if not elegiveis:
        return []

    elegiveis.sort(
        key=lambda x: int((x.get("metricas_yt") or {}).get("views") or 0),
        reverse=True,
    )
    qtd_top = max(1, math.ceil(len(elegiveis) * (1.0 - percentil)))
    return elegiveis[:qtd_top]


def _tokens_tematicos(tarefa: dict[str, Any]) -> set[str]:
    tokens: set[str] = set()
    for campo in ("tags_seo", "queries_busca"):
        vals = tarefa.get(campo) or []
        if isinstance(vals, str):
            vals = [vals]
        for v in vals:
            for pal in _normalizar_texto(str(v)).split():
                if len(pal) >= 4:
                    tokens.add(pal)
    return tokens


def encontrar_longo_relacionado(
    short: dict[str, Any],
    tarefas: list[dict[str, Any]],
    agora: Optional[datetime] = None,
    min_jaccard: float = 0.20,
    max_idade_longo_dias: int = 30,
) -> Optional[dict[str, Any]]:
    """
    Encontra o melhor video longo ja PUBLICO para um Short:
      1. Irmao direto (mesmo manifesto.chave_video)
      2. Irmao tematico (mesma categoria_editorial + Jaccard >= min_jaccard)
    """
    agora_utc = agora or datetime.now(timezone.utc).replace(tzinfo=None)
    limite_longo = agora_utc - timedelta(days=max_idade_longo_dias)
    chave_short = manifesto.chave_video(str(short.get("video_path") or ""))

    longos_publicos = [
        t for t in tarefas
        if t.get("tipo") == "longo" and _eh_video_publico_agora(t, agora_utc=agora_utc)
    ]

    # 1. Irmao direto
    for longo in longos_publicos:
        if manifesto.chave_video(str(longo.get("video_path") or "")) == chave_short and chave_short:
            return {"longo": longo, "tipo_casamento": "irmao_direto", "score": 1.0}

    # 2. Irmao tematico
    cat_short = (short.get("categoria_editorial") or "").strip().upper()
    if not cat_short or cat_short == "FORA_DO_NICHO":
        return None
    tokens_short = _tokens_tematicos(short)
    if not tokens_short:
        return None

    melhor: Optional[dict[str, Any]] = None
    melhor_score = 0.0
    for longo in longos_publicos:
        cat_longo = (longo.get("categoria_editorial") or "").strip().upper()
        if cat_longo != cat_short:
            continue
        dt_longo = _data_referencia_tarefa(longo)
        if dt_longo is not None and dt_longo < limite_longo:
            continue
        tokens_longo = _tokens_tematicos(longo)
        if not tokens_longo:
            continue
        inter = len(tokens_short & tokens_longo)
        uniao = len(tokens_short | tokens_longo)
        jaccard = inter / uniao if uniao else 0.0
        if jaccard >= min_jaccard and jaccard > melhor_score:
            melhor_score = jaccard
            melhor = {"longo": longo, "tipo_casamento": "irmao_tematico", "score": round(jaccard, 3)}

    return melhor


def _data_referencia_tarefa(tarefa: dict[str, Any]) -> Optional[datetime]:
    for campo in ("agendado_para_utc", "publishAt", "publicado_em", "criado_em"):
        dt = _parsear_dt(tarefa.get(campo))
        if dt is not None:
            return dt
    return None


def montar_descricao_com_ponte(
    descricao_atual: str,
    url_longo: str,
    titulo_longo: str,
) -> str:
    """
    Insere ou atualiza de forma idempotente a primeira linha da descricao do Short
    apontando para o video longo, respeitando sanitizacao e limite da API.
    """
    titulo_limpo = re.sub(r"\s+", " ", (titulo_longo or "Análise completa").strip())[:70]
    linha_ponte = f"{MARCADOR_LINK} {titulo_limpo} → {url_longo}"

    linhas_existentes = [
        ln for ln in (descricao_atual or "").splitlines()
        if not ln.strip().startswith(MARCADOR_LINK)
    ]
    corpo = "\n".join(linhas_existentes).lstrip("\n")
    nova = f"{linha_ponte}\n\n{corpo}".strip() if corpo else linha_ponte
    return sanitizar_descricao_youtube(nova)


def calcular_demanda_longos(
    tarefas: list[dict[str, Any]],
    agora: Optional[datetime] = None,
    top_n: int = 5,
    inelegiveis: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """
    Agrupa Shorts quentes que ainda NAO possuem longo relacionado por chave_video,
    somando views para priorizar a producao de longos e eventual resgate de fonte.
    """
    shorts_quentes = selecionar_shorts_quentes(tarefas, agora=agora)
    chaves_com_longo = {
        manifesto.chave_video(str(t.get("video_path") or ""))
        for t in tarefas
        if t.get("tipo") == "longo" and t.get("video_path")
    }
    mapa_inelegiveis = (
        inelegiveis if inelegiveis is not None else manifesto.carregar_longos_inelegiveis()
    )

    agrupado: dict[str, dict[str, Any]] = {}
    for s in shorts_quentes:
        vp = str(s.get("video_path") or "")
        chave = manifesto.chave_video(vp)
        if not chave or chave in chaves_com_longo or chave in mapa_inelegiveis:
            continue
        views = int((s.get("metricas_yt") or {}).get("views") or 0)
        if chave not in agrupado:
            agrupado[chave] = {
                "chave_video": chave,
                "video_path": vp,
                "views_shorts_soma": 0,
                "melhor_short_id": s["id"],
                "melhor_short_title": s.get("title", ""),
                "melhor_short_views": views,
                "categoria_editorial": s.get("categoria_editorial"),
            }
        agrupado[chave]["views_shorts_soma"] += views
        if views > agrupado[chave]["melhor_short_views"]:
            agrupado[chave]["melhor_short_views"] = views
            agrupado[chave]["melhor_short_id"] = s["id"]
            agrupado[chave]["melhor_short_title"] = s.get("title", "")

    ranking = sorted(agrupado.values(), key=lambda x: x["views_shorts_soma"], reverse=True)
    return ranking[:top_n]


def resgatar_fonte(
    video_path_nome: str,
    simular: bool = False,
    duracao_min_seg: int = DURACAO_MINIMA_LONGO_SEG,
) -> Optional[Path]:
    """
    Re-baixa via yt-dlp o video original para temp/<stem>.mp4 quando o .srt ainda
    existe em temp/, permitindo gerar o video longo de um tema que viralizou.
    """
    m = re.match(r"^\d{8}_([A-Za-z0-9_-]{11})_", Path(video_path_nome).name)
    if not m:
        return None
    yt_id = m.group(1)
    inelegiveis = manifesto.carregar_longos_inelegiveis()
    if yt_id in inelegiveis:
        print(
            f"⏭️  Resgate ignorado para '{Path(video_path_nome).name}' (ID {yt_id}): "
            f"marcado como inelegível ({inelegiveis[yt_id].get('duracao_seg', '?')}s < {duracao_min_seg}s)."
        )
        return None

    destino = TEMP_DIR / Path(video_path_nome).name
    srt_path = destino.with_suffix(".srt")
    if destino.exists():
        return destino
    if not srt_path.exists():
        return None
    if simular:
        print(
            f"🧪 [SIMULAÇÃO] Validaria metadados (duração >= {duracao_min_seg}s) e "
            f"resgataria fonte '{destino.name}' via yt-dlp (ID {yt_id})."
        )
        return destino

    url = f"https://www.youtube.com/watch?v={yt_id}"
    out_tpl = str(destino.with_suffix("")) + ".%(ext)s"
    ydl_opts: dict[str, Any] = {
        "format": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        "merge_output_format": "mp4",
        "outtmpl": out_tpl,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "js_runtimes": {"deno": {"path": None}, "node": {"path": None}},
        "remote_components": ["ejs:github"],
        "http_headers": {"Accept-Language": "pt-BR,pt;q=0.9"},
        "extractor_args": {
            "youtube": {"lang": ["pt"]},
            "youtubetab": {"skip": ["authcheck"]},
        },
    }
    cookies = BASE_DIR / "cookies.txt"
    if cookies.exists():
        ydl_opts["cookiefile"] = str(cookies)
        print("-> Usando cookies de autenticação em: cookies.txt")

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
        duracao = (info or {}).get("duration") if isinstance(info, dict) else None
        if duracao is not None and float(duracao) < duracao_min_seg:
            print(
                f"⏭️  Resgate cancelado para '{destino.name}' (ID {yt_id}): "
                f"duração {int(round(float(duracao)))}s < mínimo {duracao_min_seg}s. "
                "Marcando como inelegível."
            )
            manifesto.registrar_longo_inelegivel(
                destino.name,
                duracao_seg=float(duracao),
                motivo=manifesto.STATUS_LONGO_INELEGIVEL_CURTO,
                origem="ponte_shorts_longos",
                duracao_minima_seg=duracao_min_seg,
            )
            return None
        print(f"📥 Resgatando vídeo fonte '{destino.name}' via yt-dlp...")
        ydl.download([url])
    return destino if destino.exists() else None


def _carregar_playlists_cache() -> dict[str, str]:
    if not PLAYLISTS_FILE.exists():
        return {}
    try:
        return json.loads(PLAYLISTS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _salvar_playlists_cache(cache: dict[str, str]) -> None:
    PLAYLISTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    PLAYLISTS_FILE.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")


def _garantir_playlist_categoria(youtube, categoria: str, simular: bool = False) -> Optional[str]:
    cat = (categoria or "POLITICA_BRASILIA").strip().upper()
    if cat not in NOMES_PLAYLISTS_CATEGORIA:
        cat = "POLITICA_BRASILIA"
    cache = _carregar_playlists_cache()
    if cat in cache:
        return cache[cat]
    if simular:
        return None
    titulo = NOMES_PLAYLISTS_CATEGORIA[cat]
    resp = youtube.playlists().insert(
        part="snippet,status",
        body={
            "snippet": {"title": titulo, "description": "Análises completas do canal Política Direta."},
            "status": {"privacyStatus": "public"},
        },
    ).execute()
    pl_id = resp.get("id")
    if pl_id:
        cache[cat] = pl_id
        _salvar_playlists_cache(cache)
    return pl_id


def gerar_checklist_markdown(tarefas: list[dict[str, Any]]) -> str:
    linhas = [
        "# Checklist Diário — Vídeo Relacionado (YouTube Studio)",
        "",
        f"> Atualizado em: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
        "> A YouTube Data API v3 não permite definir o botão nativo **Vídeo relacionado** nos Shorts.",
        "> Abra cada link abaixo (~30s por Short), selecione o vídeo longo indicado e confirme com:",
        "> `python ponte_shorts_longos.py --confirmar <SHORT_YOUTUBE_ID>`",
        "",
        "| Feito | Short (Views) | Vídeo Longo Indicado | Link Direto Studio |",
        "|---|---|---|---|",
    ]
    pendentes = [
        t for t in tarefas
        if isinstance(t.get("ponte_longo"), dict)
        and t["ponte_longo"].get("relacionado_studio") == "pendente"
        and t.get("youtube_video_id")
    ]
    if not pendentes:
        linhas.append("| — | Nenhum Short pendente de vínculo no Studio. | — | — |")
    else:
        for t in pendentes:
            ponte = t["ponte_longo"]
            views = int((t.get("metricas_yt") or {}).get("views") or 0)
            sid = t["youtube_video_id"]
            stitle = (t.get("title") or "")[:45]
            ltitle = (ponte.get("longo_title") or ponte.get("longo_youtube_id") or "")[:45]
            studio_url = f"https://studio.youtube.com/video/{sid}/edit"
            linhas.append(f"| [ ] | `{sid}` ({views} views) — {stitle} | {ltitle} (`{ponte.get('longo_youtube_id')}`) | [Editar no Studio]({studio_url}) |")

    return "\n".join(linhas) + "\n"


def aplicar_pontes(
    youtube,
    tarefas: list[dict[str, Any]],
    max_ops: int = MAX_OPS_POR_EXECUCAO,
    simular: bool = False,
    agora: Optional[datetime] = None,
    min_idade_horas: float = JANELA_PROTECAO_HORAS,
) -> dict[str, int]:
    """
    Aplica a ponte Short -> Longo na descricao e playlist para Shorts quentes
    que possuem longo relacionado publico e ainda nao tem ponte aplicada.
    Bloqueia mutacoes via videos().update() em Shorts publicados ha menos de 48h.
    """
    agora_utc = agora or datetime.now(timezone.utc).replace(tzinfo=None)
    resumo = {
        "aplicadas": 0,
        "puladas_janela_48h": 0,
        "puladas_sem_longo": 0,
        "erros_cota": 0,
        "erros_http": 0,
    }
    shorts_quentes = selecionar_shorts_quentes(tarefas, agora=agora_utc)
    updates: dict[str, dict[str, Any]] = {}
    playlists_inseridas: set[str] = set()

    for short in shorts_quentes:
        if resumo["aplicadas"] >= max_ops:
            break
        ponte_atual = short.get("ponte_longo") or {}
        if ponte_atual.get("descricao_atualizada_em"):
            continue

        bloqueado_48h, idade_h = short_em_janela_protecao(
            short,
            agora_utc=agora_utc,
            janela_horas=min_idade_horas,
        )
        if bloqueado_48h:
            resumo["puladas_janela_48h"] += 1
            idade_txt = f"{idade_h:.1f}h" if idade_h is not None else "<48h"
            print(
                f"⏳ puladas_janela_48h: Short [{short.get('id')}] ({short.get('youtube_video_id')}) "
                f"publicado há {idade_txt} (< {int(min_idade_horas)}h); mantendo descrição intocada."
            )
            continue

        match = encontrar_longo_relacionado(short, tarefas, agora=agora_utc)
        if not match:
            resumo["puladas_sem_longo"] += 1
            continue

        longo = match["longo"]
        sid = short["youtube_video_id"]
        lid = longo["youtube_video_id"]
        url_longo = f"https://youtu.be/{lid}"

        if simular:
            print(f"🧪 [SIMULAÇÃO] Ponte [{short['id']}] ({sid}) -> [{longo['id']}] ({lid}) [{match['tipo_casamento']}]")
            resumo["aplicadas"] += 1
            continue

        try:
            resp = youtube.videos().list(part="snippet", id=sid).execute()
            items = resp.get("items") or []
            if not items:
                continue
            snippet = dict(items[0]["snippet"])

            if _data_publicacao_utc(short) is None and min_idade_horas > 0:
                dt_api = _parsear_dt(snippet.get("publishedAt"))
                if dt_api is not None:
                    idade_api_h = (agora_utc - dt_api).total_seconds() / 3600.0
                    if idade_api_h < min_idade_horas:
                        resumo["puladas_janela_48h"] += 1
                        print(
                            f"⏳ puladas_janela_48h: Short [{short.get('id')}] ({sid}) "
                            f"publicado na API há {idade_api_h:.1f}h (< {int(min_idade_horas)}h); pulando update."
                        )
                        continue

            titulo_bruto = snippet.get("title") or short.get("title") or "Short"
            desc_com_ponte = montar_descricao_com_ponte(
                snippet.get("description", ""),
                url_longo=url_longo,
                titulo_longo=longo.get("title", ""),
            )
            titulo_limpo, desc_limpa = sanitizar_metadados_youtube(titulo_bruto, desc_com_ponte)
            snippet["title"] = titulo_limpo
            snippet["categoryId"] = snippet.get("categoryId") or "25"
            snippet["description"] = desc_limpa
            youtube.videos().update(
                part="snippet",
                body={"id": sid, "snippet": snippet},
            ).execute()

            if lid not in playlists_inseridas:
                pl_id = _garantir_playlist_categoria(youtube, longo.get("categoria_editorial", ""), simular=False)
                if pl_id:
                    try:
                        youtube.playlistItems().insert(
                            part="snippet",
                            body={
                                "snippet": {
                                    "playlistId": pl_id,
                                    "resourceId": {"kind": "youtube#video", "videoId": lid},
                                }
                            },
                        ).execute()
                        playlists_inseridas.add(lid)
                    except HttpError:
                        pass

            views_longo_agora = int((longo.get("metricas_yt") or {}).get("views") or 0)
            updates[short["id"]] = {
                "ponte_longo": {
                    "longo_id": longo["id"],
                    "longo_youtube_id": lid,
                    "longo_title": longo.get("title", ""),
                    "tipo_casamento": match["tipo_casamento"],
                    "descricao_atualizada_em": manifesto.agora_iso(),
                    "relacionado_studio": "pendente",
                    "views_longo_inicio": views_longo_agora,
                    "views_longo_hist": [{"data": manifesto.agora_iso(), "views": views_longo_agora}],
                }
            }
            resumo["aplicadas"] += 1
            print(f"🔗 Ponte aplicada: Short {sid} -> Longo {lid} ({match['tipo_casamento']})")
        except HttpError as e:
            if e.resp.status == 403 and "quotaExceeded" in str(e):
                print("⚠️ Cota da YouTube API excedida durante ponte. Interrompendo com segurança.")
                resumo["erros_cota"] += 1
                break
            resumo["erros_http"] += 1
            print(f"⚠️ Erro HTTP na ponte {sid}: {e}")

    if updates and not simular:
        manifesto.atualizar_campos(updates)
        tarefas = manifesto.carregar()

    if not simular:
        CHECKLIST_FILE.parent.mkdir(parents=True, exist_ok=True)
        CHECKLIST_FILE.write_text(gerar_checklist_markdown(tarefas), encoding="utf-8")

    return resumo


def executar_radar(simular: bool = False, resgatar: bool = True) -> list[dict[str, Any]]:
    tarefas = manifesto.carregar()
    demanda = calcular_demanda_longos(tarefas)
    if not simular:
        DEMANDA_FILE.parent.mkdir(parents=True, exist_ok=True)
        DEMANDA_FILE.write_text(json.dumps(demanda, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"📡 Radar de demanda: {len(demanda)} tema(s) quente(s) sem vídeo longo.")
    for item in demanda:
        print(f"   • {item['chave_video']} | {item['views_shorts_soma']} views nos Shorts | {item['melhor_short_title'][:50]}")

    if resgatar and demanda:
        for item in demanda:
            vp = item["video_path"]
            if not (TEMP_DIR / Path(vp).name).exists() and (TEMP_DIR / Path(vp).name).with_suffix(".srt").exists():
                if resgatar_fonte(vp, simular=simular):
                    break
        if not simular:
            inelegiveis_apos = manifesto.carregar_longos_inelegiveis()
            demanda_filtrada = [
                item for item in demanda
                if item.get("chave_video") not in inelegiveis_apos
            ]
            if len(demanda_filtrada) != len(demanda):
                demanda = demanda_filtrada
                DEMANDA_FILE.parent.mkdir(parents=True, exist_ok=True)
                DEMANDA_FILE.write_text(json.dumps(demanda, indent=2, ensure_ascii=False), encoding="utf-8")
    return demanda


def confirmar_studio(short_youtube_id: str) -> bool:
    tarefas = manifesto.carregar()
    for t in tarefas:
        if t.get("youtube_video_id") == short_youtube_id and isinstance(t.get("ponte_longo"), dict):
            ponte = dict(t["ponte_longo"])
            ponte["relacionado_studio"] = "feito"
            ponte["relacionado_confirmado_em"] = manifesto.agora_iso()
            manifesto.atualizar_tarefa(t["id"], {"ponte_longo": ponte})
            CHECKLIST_FILE.write_text(gerar_checklist_markdown(manifesto.carregar()), encoding="utf-8")
            print(f"✅ Vídeo relacionado confirmado para {short_youtube_id}.")
            return True
    print(f"⚠️ Short {short_youtube_id} não encontrado com ponte pendente.")
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Ponte Shorts -> Longos e Radar de Demanda.")
    parser.add_argument("--radar", action="store_true", help="Calcula demanda de longos e resgata até 1 fonte.")
    parser.add_argument("--aplicar", action="store_true", help="Aplica links na descrição, playlist e checklist.")
    parser.add_argument("--confirmar", metavar="SHORT_YT_ID", help="Confirma vínculo 'Vídeo relacionado' no Studio.")
    parser.add_argument("--max-ops", type=int, default=MAX_OPS_POR_EXECUCAO, help="Máximo de pontes por execução.")
    parser.add_argument("--simular", action="store_true", help="Executa sem alterar API ou manifesto.")
    args = parser.parse_args()

    if args.confirmar:
        confirmar_studio(args.confirmar.strip())
        return
    if args.radar:
        executar_radar(simular=args.simular)
    if args.aplicar:
        import publicar_youtube
        youtube = None if args.simular else publicar_youtube.obter_servico_youtube()
        res = aplicar_pontes(youtube, manifesto.carregar(), max_ops=args.max_ops, simular=args.simular)
        print(f"🏁 Ponte concluída: {res}")
        if res.get("erros_http", 0) > 0:
            print(f"❌ {res['erros_http']} erro(s) HTTP durante atualização da ponte Shorts -> Longos.")
            sys.exit(1)


if __name__ == "__main__":
    main()
