"""
Curadoria e Renderização Automática de Vídeos Longos (16:9) — Canal Política Direta.

Seleciona o vídeo fonte mais quente/recente com >= 10 minutos em temp/ que ainda
não possui um vídeo longo gerado no manifesto, pede ao Gemini o melhor bloco
contínuo de 8 a 15 minutos com metadados de SEO e narração, renderiza em 16:9
com vinhetas (render_longo.py), gera a thumbnail (gerar_thumbnail_longo.py) e
registra no manifesto com tipo="longo".
"""

import argparse
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from google import genai
from google.genai import types

import gerar_thumbnail_longo
import manifesto
import otimizador_youtube_ptbr
import render_longo
import validador_packaging

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
ENV_FILE = BASE_DIR / ".env"
HISTORICO_SRT_FILE = BASE_DIR / "historico_srt_analisados.txt"
DEMANDA_FILE = TEMP_DIR / "demanda_longos.json"
MODELO_GEMINI_PADRAO = "gemini-2.5-flash"
NOTA_AFINIDADE_MINIMA = 85
DURACAO_MINIMA_LONGO_SEG = 600
CATEGORIAS_EDITORIAIS_VALIDAS = {
    "UTILIDADE_PUBLICA",
    "ECONOMIA_BOLSO",
    "POLITICA_BRASILIA",
    "DIREITOS_SOCIAIS",
    "GEOPOLITICA_BRASIL",
    "FORA_DO_NICHO",
}


def _duracao_video_segundos(video_path: Path) -> float:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(video_path),
            ],
            text=True,
        ).strip()
        return float(out)
    except Exception:
        return 0.0


def _extrair_video_id(nome_arquivo: str) -> str:
    m = re.match(r"^\d{8}_([A-Za-z0-9_-]{11})_", nome_arquivo)
    return m.group(1) if m else Path(nome_arquivo).stem[:16]


def _resumir_srt_para_gemini(srt_path: Path, max_chars: int = 28000) -> str:
    """Lê o SRT e compacta timestamps + texto para caber com folga no prompt."""
    linhas_out = []
    blocos = srt_path.read_text(encoding="utf-8", errors="ignore").split("\n\n")
    for b in blocos:
        partes = [p.strip() for p in b.strip().splitlines() if p.strip()]
        if len(partes) >= 3 and "-->" in partes[1]:
            ts_ini = partes[1].split("-->")[0].strip().split(",")[0]
            texto = " ".join(partes[2:])
            linhas_out.append(f"[{ts_ini}] {texto}")
    conteudo = "\n".join(linhas_out)
    if len(conteudo) > max_chars:
        conteudo = conteudo[:max_chars] + "\n...[transcrição truncada]..."
    return conteudo


def _hhmmss_para_seg(ts: str) -> float:
    partes = ts.strip().split(":")
    if len(partes) == 3:
        return int(partes[0]) * 3600 + int(partes[1]) * 60 + float(partes[2].replace(",", "."))
    if len(partes) == 2:
        return int(partes[0]) * 60 + float(partes[1].replace(",", "."))
    return float(ts)


def _extrair_data_e_ano_video(nome_arquivo: str) -> tuple[str, int]:
    m = re.match(r"^(\d{4})(\d{2})(\d{2})_", Path(nome_arquivo).name)
    if m:
        ano, mes, dia = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 2020 <= ano <= 2035 and 1 <= mes <= 12 and 1 <= dia <= 31:
            return f"{ano:04d}-{mes:02d}-{dia:02d} (ano {ano})", ano
    hoje = datetime.now()
    return f"{hoje:%Y-%m-%d} (ano {hoje.year})", hoje.year


def _preparar_inicio_e_gancho_longo(
    srt_path: Path,
    ini_s: float,
    fim_s: float,
    dados_gemini: dict[str, Any],
) -> tuple[float, Optional[float], Optional[float]]:
    """
    Ajusta o início do bloco longo pulando saudações iniciais ('Oi gente...', 'Olá...')
    e valida um teaser distinto do miolo para o gancho de abertura (evitando repetir
    os primeiros segundos em 00:00 e 00:33).
    """
    try:
        conteudo_srt = srt_path.read_text(encoding="utf-8", errors="replace")
        segmentos = otimizador_youtube_ptbr.parse_srt_segmentos(conteudo_srt)
    except Exception:
        segmentos = []

    novo_ini = float(ini_s)
    if segmentos:
        # Encontra primeiro segmento limpo no início do bloco (máx +25s)
        idx_base = next(
            (i for i, s in enumerate(segmentos) if s["end"] > ini_s + 0.1 and s["start"] >= ini_s - 1.0),
            None,
        )
        if idx_base is not None:
            for j in range(idx_base, min(len(segmentos), idx_base + 8)):
                if (segmentos[j]["start"] - ini_s) > 25.0:
                    break
                if (fim_s - segmentos[j]["start"]) < 420.0:
                    break
                if not otimizador_youtube_ptbr._segmento_tem_abertura_fraca(j, segmentos):
                    novo_ini = round(float(segmentos[j]["start"]), 3)
                    break

    gancho_ini: Optional[float] = None
    gancho_fim: Optional[float] = None
    g_start_raw = dados_gemini.get("gancho_start_hhmmss")
    g_end_raw = dados_gemini.get("gancho_end_hhmmss")
    if g_start_raw and g_end_raw:
        try:
            g_ini_cand = _hhmmss_para_seg(str(g_start_raw))
            g_fim_cand = _hhmmss_para_seg(str(g_end_raw))
            if segmentos:
                g_ini_cand, g_fim_cand, _ = otimizador_youtube_ptbr.ajustar_limites_para_srt(
                    g_ini_cand, g_fim_cand, segmentos, duracao_min=6.0
                )
            dur_g = g_fim_cand - g_ini_cand
            if (
                g_ini_cand >= (novo_ini + 20.0)
                and g_fim_cand <= (fim_s - 10.0)
                and 6.0 <= dur_g <= 15.0
            ):
                aval_g = otimizador_youtube_ptbr.validar_abertura_corte_srt(
                    g_ini_cand, "", segmentos
                )
                if aval_g["score"] >= 80:
                    gancho_ini = round(g_ini_cand, 3)
                    gancho_fim = round(g_fim_cand, 3)
        except Exception:
            gancho_ini, gancho_fim = None, None

    return novo_ini, gancho_ini, gancho_fim


def selecionar_metadados_longo(
    dados_gemini: dict[str, Any],
    ano_referencia: Optional[int] = None,
) -> dict[str, Any]:
    """
    Consolida embalagem vencedora (yt-package), narração vencedora (yt-script PT-BR),
    SEO validado (yt-seo) e capítulos brutos, com fallback total para JSON legado.
    """
    opcoes_pack = dados_gemini.get("opcoes_packaging")
    if not isinstance(opcoes_pack, list) or not opcoes_pack:
        opcoes_pack = [
            {
                "title": str(dados_gemini.get("title") or "Vídeo Política Direta").strip(),
                "linha_principal": str(dados_gemini.get("linha_principal") or "POLÍTICA DIRETA").strip(),
                "linha_secundaria": str(dados_gemini.get("linha_secundaria") or "VEJA OS DETALHES").strip(),
                "titulo_capa": str(dados_gemini.get("titulo_capa") or "").strip(),
            }
        ]
    pack_vencedor, pack_aval = validador_packaging.selecionar_melhor_packaging_longo(
        opcoes_pack, ano_referencia=ano_referencia
    )

    opcoes_narr = dados_gemini.get("opcoes_narracao_intro")
    if isinstance(opcoes_narr, list) and opcoes_narr:
        narr_vencedora, narr_aval = otimizador_youtube_ptbr.selecionar_melhor_narracao_ptbr(opcoes_narr)
    else:
        narr_vencedora, narr_aval = otimizador_youtube_ptbr.selecionar_melhor_narracao_ptbr(
            [str(dados_gemini.get("texto_narracao_intro") or "").strip()]
        )

    texto_pub = str(dados_gemini.get("texto_publicacao") or "").strip()
    resumo_topo = str(dados_gemini.get("resumo_topo_seo") or "").strip()
    if not resumo_topo and texto_pub:
        resumo_topo = texto_pub.split("\n\n")[0].strip()[:200]

    queries_raw = dados_gemini.get("queries_busca") or []
    if isinstance(queries_raw, str):
        queries_busca = [q.strip() for q in queries_raw.split(",") if q.strip()][:3]
    elif isinstance(queries_raw, list):
        queries_busca = [str(q).strip() for q in queries_raw if str(q).strip()][:3]
    else:
        queries_busca = []

    title_final = str(pack_vencedor.get("title") or dados_gemini.get("title") or "").strip()
    seo_res = otimizador_youtube_ptbr.validar_seo_youtube(
        title=title_final,
        descricao_topo=resumo_topo,
        queries_busca=queries_busca,
        tags_seo=dados_gemini.get("tags_seo"),
        eh_longo=True,
    )

    capitulos_brutos = dados_gemini.get("capitulos")
    if not isinstance(capitulos_brutos, list):
        capitulos_brutos = []

    return {
        "title": title_final,
        "titulo_capa": str(pack_vencedor.get("titulo_capa") or dados_gemini.get("titulo_capa") or "").strip(),
        "linha_principal": str(pack_vencedor.get("linha_principal") or dados_gemini.get("linha_principal") or "").strip(),
        "linha_secundaria": str(pack_vencedor.get("linha_secundaria") or dados_gemini.get("linha_secundaria") or "").strip(),
        "packaging_score": int(pack_aval["score"]),
        "texto_narracao_intro": narr_vencedora,
        "hook_score": int(narr_aval["score"]),
        "titulo_cartela_l1": str(dados_gemini.get("titulo_cartela_l1") or "POLÍTICA DIRETA").strip(),
        "titulo_cartela_l2": str(dados_gemini.get("titulo_cartela_l2") or "").strip(),
        "resumo_topo_seo": resumo_topo,
        "queries_busca": queries_busca,
        "tags_seo": seo_res["tags_limpas"],
        "seo_score": int(seo_res["score"]),
        "capitulos_brutos": capitulos_brutos,
        "texto_publicacao": texto_pub,
        "hashtags": str(dados_gemini.get("hashtags") or "#PolíticaDireta #Notícias").strip(),
    }


def video_descartado_no_manifesto(
    video_name: str,
    tarefas: list[dict[str, Any]],
) -> bool:
    """Retorna True se o vídeo teve cortes avaliados na Etapa 4 e TODOS foram descartados."""
    chave = manifesto.chave_video(video_name)
    cortes_video = [
        t for t in tarefas
        if t.get("tipo") != "longo"
        and t.get("video_path")
        and manifesto.chave_video(str(t.get("video_path") or "")) == chave
    ]
    return bool(cortes_video) and all(
        t.get("status") == manifesto.STATUS_DESCARTADO for t in cortes_video
    )


def _carregar_historico_srt(historico_file: Optional[Path] = None) -> set[str]:
    """Carrega o conjunto de arquivos .srt já analisados na Etapa 4."""
    alvo = historico_file if historico_file is not None else HISTORICO_SRT_FILE
    if not alvo.exists():
        return set()
    return {
        linha.strip()
        for linha in alvo.read_text(encoding="utf-8", errors="ignore").splitlines()
        if linha.strip()
    }


def video_vetado_sem_cortes_no_historico(
    video_name: str,
    tarefas: list[dict[str, Any]],
    analisados_srt: set[str],
) -> bool:
    """
    Retorna True se o .srt já passou pela Etapa 4 (historico_srt_analisados.txt)
    sem gerar nenhuma tarefa no manifesto (veto implícito da Etapa 4).
    """
    srt_name = Path(video_name).with_suffix(".srt").name
    if srt_name not in analisados_srt:
        return False
    chave = manifesto.chave_video(video_name)
    for t in tarefas:
        vp = str(t.get("video_path") or "")
        if vp and manifesto.chave_video(vp) == chave:
            return False
    return True


def avaliar_afinidade_longo(
    dados_gemini: dict[str, Any],
    min_afinidade: int = NOTA_AFINIDADE_MINIMA,
) -> dict[str, Any]:
    """Valida o portão editorial de vídeos longos em modo fail-closed."""
    vetado_raw = dados_gemini.get("vetado", False)
    if isinstance(vetado_raw, str):
        vetado_flag = vetado_raw.strip().lower() in {"true", "1", "sim", "yes"}
    else:
        vetado_flag = bool(vetado_raw)

    nota_raw = dados_gemini.get("nota_afinidade")
    if nota_raw is None or isinstance(nota_raw, bool):
        nota_afin = 0
    else:
        try:
            nota_afin = max(0, min(100, int(round(float(nota_raw)))))
        except (TypeError, ValueError):
            nota_afin = 0

    categoria = str(dados_gemini.get("categoria_editorial") or "").strip().upper()
    if categoria not in CATEGORIAS_EDITORIAIS_VALIDAS:
        categoria = "FORA_DO_NICHO"

    justificativa = str(dados_gemini.get("justificativa_afinidade") or "").strip()
    aprovado = (
        not vetado_flag
        and nota_afin >= min_afinidade
        and categoria != "FORA_DO_NICHO"
    )
    return {
        "aprovado": aprovado,
        "vetado": vetado_flag,
        "nota_afinidade": nota_afin,
        "categoria_editorial": categoria,
        "justificativa_afinidade": justificativa,
    }


def curar_e_renderizar_longo(
    limite: int = 1,
    simular: bool = False,
    min_afinidade: int = NOTA_AFINIDADE_MINIMA,
) -> int:
    load_dotenv(ENV_FILE)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("❌ GEMINI_API_KEY não configurada no .env.")
        return 0

    tarefas = manifesto.carregar()
    vetados = manifesto.carregar_videos_vetados()
    inelegiveis = manifesto.carregar_longos_inelegiveis()
    analisados_srt = _carregar_historico_srt()
    videos_com_longo = {
        manifesto.chave_video(str(t.get("video_path") or ""))
        for t in tarefas
        if t.get("tipo") == "longo" and t.get("video_path")
    }

    originais_com_srt = sorted(
        [
            p for p in TEMP_DIR.glob("*.mp4")
            if not p.name.startswith(("corte_", "gancho_", "conteudo_", "cartela_", "norm_", "yt_upload_"))
            and p.with_suffix(".srt").exists()
        ],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    candidatos_sem_longo = [
        p for p in originais_com_srt
        if manifesto.chave_video(p.name) not in videos_com_longo
    ]
    ja_com_longo = len(originais_com_srt) - len(candidatos_sem_longo)

    candidatos: list[Path] = []
    pulados_vetados = 0
    pulados_duracao = 0
    demanda_por_chave: dict[str, dict[str, Any]] = {}
    if DEMANDA_FILE.exists():
        try:
            for d in json.loads(DEMANDA_FILE.read_text(encoding="utf-8")):
                if d.get("chave_video"):
                    demanda_por_chave[d["chave_video"]] = d
        except Exception:
            pass
    for p in candidatos_sem_longo:
        chave = manifesto.chave_video(p.name)
        if chave in inelegiveis:
            pulados_duracao += 1
            print(
                f"⏭️ Pulando '{p.name}': marcado como inelegível por duração curta "
                f"({inelegiveis[chave].get('duracao_seg', '?')}s < {DURACAO_MINIMA_LONGO_SEG}s)."
            )
            continue
        if chave in vetados:
            pulados_vetados += 1
            motivo_veto = vetados[chave].get("motivo") or "vetado anteriormente"
            print(f"🚫 Pulando '{p.name}': vídeo vetado na curadoria ({motivo_veto}).")
            continue
        if video_descartado_no_manifesto(p.name, tarefas):
            pulados_vetados += 1
            print(
                f"🚫 Pulando '{p.name}': todos os cortes da Etapa 4 foram descartados por baixa afinidade."
            )
            continue
        if video_vetado_sem_cortes_no_historico(p.name, tarefas, analisados_srt):
            pulados_vetados += 1
            motivo_veto = "Analisado na Etapa 4 sem cortes aprovados no manifesto (veto implícito)."
            print(
                f"🚫 Pulando '{p.name}': já analisado na Etapa 4 sem cortes aprovados no manifesto (veto implícito)."
            )
            if not simular:
                manifesto.registrar_video_vetado(
                    p.name,
                    motivo=motivo_veto,
                    origem="analisar_srt_historico",
                    nota_afinidade=0,
                    categoria_editorial="FORA_DO_NICHO",
                )
            continue
        candidatos.append(p)

    # Prioriza candidatos que estao no radar de demanda (ordenados por soma de views dos Shorts)
    candidatos.sort(
        key=lambda p: (
            1 if manifesto.chave_video(p.name) in demanda_por_chave else 0,
            demanda_por_chave.get(manifesto.chave_video(p.name), {}).get("views_shorts_soma", 0),
            p.stat().st_mtime,
        ),
        reverse=True,
    )

    print(
        f"🎞️  Curadoria de longos: {len(candidatos)} candidato(s) pendente(s) com .srt em temp/ "
        f"(já possuem longo: {ja_com_longo}, vetados: {pulados_vetados})."
    )
    if not candidatos:
        print(
            "ℹ️  Curadoria de longos: nenhum vídeo original elegível encontrado em temp/ "
            "(sem .mp4+.srt pendentes ou todos já possuem vídeo longo / foram vetados)."
        )
        return 0

    client = genai.Client(api_key=api_key)
    gerados = 0
    avaliados = 0
    vetados_editorial = 0
    for video_path in candidatos:
        if gerados >= limite:
            break
        dur_total = _duracao_video_segundos(video_path)
        if dur_total < DURACAO_MINIMA_LONGO_SEG:  # Precisa de pelo menos 10 min para gerar um longo de 8-15 min
            pulados_duracao += 1
            print(
                f"⏭️  Pulando '{video_path.name}': duração ({int(dur_total)}s / {dur_total/60:.1f} min) "
                "inferior ao mínimo de 10 min (600s)."
            )
            if not simular and dur_total > 0:
                manifesto.registrar_longo_inelegivel(
                    video_path.name,
                    duracao_seg=dur_total,
                    motivo=manifesto.STATUS_LONGO_INELEGIVEL_CURTO,
                    origem="curadoria_longos",
                    duracao_minima_seg=DURACAO_MINIMA_LONGO_SEG,
                )
            continue

        avaliados += 1
        srt_path = video_path.with_suffix(".srt")
        vid_id = _extrair_video_id(video_path.name)
        data_video, ano_referencia = _extrair_data_e_ano_video(video_path.name)
        print(f"🔎 Analisando candidato a vídeo longo: {video_path.name} ({int(dur_total/60)} min)")

        srt_resumo = _resumir_srt_para_gemini(srt_path)
        demanda_info = demanda_por_chave.get(manifesto.chave_video(video_path.name))
        bloco_demanda = ""
        if demanda_info:
            bloco_demanda = (
                "\n### CONTEXTO DE DEMANDA (Short viral do mesmo tema)\n"
                f"O Short \"{demanda_info.get('melhor_short_title', '')}\" teve "
                f"{demanda_info.get('melhor_short_views', 0)} views. O público já chega com este gancho.\n"
                "- Escolha o bloco que APROFUNDA esse mesmo assunto (o trecho do Short deve estar contido ou adjacente).\n"
                "- O title do longo deve prometer a 'versão completa/análise' desse tema, sem repetir o título do Short.\n"
            )
        prompt = f"""
Você é o editor-chefe do canal Política Direta (YouTube 16:9).
Analise a transcrição abaixo do vídeo '{video_path.name}' (data de referência: {data_video}, duração total {int(dur_total)}s).
{bloco_demanda}

### PORTÃO DE AFINIDADE EDITORIAL (PODER DE VETO — POLÍTICA DIRETA)
O canal Política Direta tem público focado em **política nacional, economia real, bolso do cidadão, direitos sociais e decisões de Brasília**. Você TEM PODER DE VETO: **NUNCA aprove um vídeo longo fora da linha editorial do canal**.
- **APROVAR (`nota_afinidade` >= {min_afinidade}):** impacto direto no bolso do cidadão (salário, impostos, INSS, programas sociais, juros, inflação), embates e decisões relevantes em Brasília (Planalto, Congresso, Câmara, Senado, STF), direitos sociais/trabalhistas ou geopolítica com impacto concreto no Brasil.
- **VETAR (`vetado`: true e `nota_afinidade` < {min_afinidade}):** cultura, livros, literatura, poesia, romance, música, coral, orquestra, cinema, teatro, novelas, esportes, culinária, turismo, homenagens cerimoniais, sessões solenes ou pautas mornas/burocráticas sem impacto prático no brasileiro.

Se o vídeo não atingir `nota_afinidade >= {min_afinidade}` ou for `"FORA_DO_NICHO"`, retorne APENAS um JSON válido com `"vetado": true`, `"nota_afinidade"`, `"categoria_editorial"` e `"justificativa_afinidade"`.
Caso aprovado, escolha O MELHOR bloco contínuo de **8 a 15 minutos** (entre 480s e 900s) e retorne APENAS um JSON válido (sem markdown) com estas chaves exatas:
- "vetado": boolean (`false` quando aprovado, `true` quando vetado)
- "nota_afinidade": inteiro de 0 a 100 avaliando rigorosamente a afinidade com o canal Política Direta
- "categoria_editorial": exatamente uma de `"UTILIDADE_PUBLICA"`, `"ECONOMIA_BOLSO"`, `"POLITICA_BRASILIA"`, `"DIREITOS_SOCIAIS"`, `"GEOPOLITICA_BRASIL"` ou `"FORA_DO_NICHO"`
- "justificativa_afinidade": 1 frase objetiva explicando o motivo da aprovação ou veto
- "start_hhmmss": string "HH:MM:SS" do início do bloco (PULE saudações iniciais como "Oi gente...", "Olá pessoal..."; comece diretamente no conteúdo)
- "end_hhmmss": string "HH:MM:SS" do fim do bloco
- "gancho_start_hhmmss": string "HH:MM:SS" de um teaser de 8 a 12 segundos no MIOLO do bloco (pelo menos 25s após `start_hhmmss`) com frase completa de alto impacto/dado concreto — PROIBIDO saudação ou conector
- "gancho_end_hhmmss": string "HH:MM:SS" do fim do teaser (8 a 12s após `gancho_start_hhmmss`)
- "opcoes_packaging": array com 3 variações complementares de embalagem (a thumbnail usa a logo oficial do canal: NÃO gere selos como URGENTE, AO VIVO, EXCLUSIVO ou ALERTA em nenhuma linha), cada uma com:
  - "title": título SEO para YouTube (máx 60 chars ideal, máx 90, PT-BR, com dado concreto ou pergunta; corrija eventuais anos anacrônicos de transcrição STT considerando {data_video})
  - "linha_principal": 2-3 palavras em CAIXA ALTA para thumbnail (SEM repetir palavras do title e SEM selos sensacionalistas)
  - "linha_secundaria": frase curta de impacto entre aspas (máx 4 palavras, SEM repetir o title)
  - "titulo_capa": frase curta de impacto para capa
- "opcoes_narracao_intro": array com 3 opções de gancho jornalístico PT-BR (18 a 35 palavras cada) com dado concreto/impacto no cidadão. PROIBIDO começar com "Olá", "Oi", "Seja bem-vindo" ou "Você está no Política Direta"
- "titulo_cartela_l1": título curto em CAIXA ALTA para a cartela (máx 4 palavras)
- "titulo_cartela_l2": subtítulo para a cartela (máx 8 palavras)
- "resumo_topo_seo": 1 a 2 frases curtas (máx 200 chars) para as 2 primeiras linhas acima do "...mais", contendo os termos de "queries_busca"
- "queries_busca": array com 3 buscas reais que um brasileiro digitaria no YouTube
- "tags_seo": array com 12 a 15 tags curtas de desambiguação (nomes próprios, cargos, siglas, leis — SEM #)
- "capitulos": array com 4 a 6 marcos cronológicos dentro do bloco escolhido, cada um com {{"timestamp_hhmmss": "HH:MM:SS", "titulo": "3 a 5 palavras"}}
- "texto_publicacao": descrição em 3 parágrafos curtos com resumo e pergunta para comentários
- "hashtags": string com 5 hashtags começando com #PolíticaDireta

TRANSCRIÇÃO:
{srt_resumo}
"""
        try:
            print(f"🤖 Consultando Gemini ({MODELO_GEMINI_PADRAO} via google.genai) para '{video_path.name}'...")
            resp = client.models.generate_content(
                model=MODELO_GEMINI_PADRAO,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.3,
                    response_mime_type="application/json",
                ),
            )
            raw = (resp.text or "").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
            dados = json.loads(raw)

            aval_editorial = avaliar_afinidade_longo(dados, min_afinidade=min_afinidade)
            if not aval_editorial["aprovado"]:
                motivo_veto = (
                    aval_editorial["justificativa_afinidade"]
                    or f"Reprovado na curadoria de longos (afinidade {aval_editorial['nota_afinidade']}/100 | {aval_editorial['categoria_editorial']})."
                )
                print(
                    f"🚫 Vídeo longo vetado pela curadoria editorial '{video_path.name}' "
                    f"(afinidade {aval_editorial['nota_afinidade']}/100 | {aval_editorial['categoria_editorial']}): "
                    f"{motivo_veto}"
                )
                if not simular:
                    manifesto.registrar_video_vetado(
                        video_path.name,
                        motivo=motivo_veto,
                        origem="curadoria_longos",
                        nota_afinidade=aval_editorial["nota_afinidade"],
                        categoria_editorial=aval_editorial["categoria_editorial"],
                    )
                vetados_editorial += 1
                continue

            ini_s = _hhmmss_para_seg(dados["start_hhmmss"])
            fim_s = _hhmmss_para_seg(dados["end_hhmmss"])
            if fim_s - ini_s < 420 or fim_s > dur_total:
                print(f"⚠️ Intervalo inválido ({ini_s}s -> {fim_s}s). Pulando...")
                continue

            ini_s, gancho_ini, gancho_fim = _preparar_inicio_e_gancho_longo(
                srt_path, ini_s, fim_s, dados
            )
            meta = selecionar_metadados_longo(dados, ano_referencia=ano_referencia)

            if simular:
                inicio_cap_sim = ini_s if gancho_ini is not None else min(ini_s + 12.0, fim_s - 1.0)
                cap_sim = otimizador_youtube_ptbr.construir_e_validar_capitulos(
                    meta["capitulos_brutos"],
                    inicio_bloco_seg=inicio_cap_sim,
                    duracao_total_video_seg=(fim_s - inicio_cap_sim) + 26.0,
                    offset_abertura_seg=26.0,
                )
                print(
                    f"🧪 [SIMULAÇÃO] Longo planejado: {meta['title']} ({int((fim_s-ini_s)/60)} min) "
                    f"| Afin: {aval_editorial['nota_afinidade']}/100 ({aval_editorial['categoria_editorial']}) "
                    f"| Pack: {meta['packaging_score']} | Hook: {meta['hook_score']} | SEO: {meta['seo_score']} "
                    f"| Capítulos: {len(cap_sim['capitulos'])}"
                )
                gerados += 1
                continue

            nome_id = f"{vid_id}_auto"
            render_res = render_longo.renderizar_video_longo_com_metadados(
                video_fonte=video_path,
                inicio_seg=ini_s,
                fim_seg=fim_s,
                nome_identificador=nome_id,
                texto_narracao_intro=meta["texto_narracao_intro"],
                titulo_cartela_l1=meta["titulo_cartela_l1"],
                titulo_cartela_l2=meta["titulo_cartela_l2"],
                gancho_inicio_seg=gancho_ini,
                gancho_fim_seg=gancho_fim,
            )
            video_out = render_res["video_path"]
            inicio_conteudo_efetivo = float(render_res.get("inicio_conteudo_efetivo_seg", ini_s))
            cap_res = otimizador_youtube_ptbr.construir_e_validar_capitulos(
                meta["capitulos_brutos"],
                inicio_bloco_seg=inicio_conteudo_efetivo,
                duracao_total_video_seg=render_res["duracao_total_seg"],
                offset_abertura_seg=render_res["offset_conteudo_seg"],
            )

            thumb_out = OUTPUT_DIR / f"thumb_longo_{nome_id}.jpg"
            gerar_thumbnail_longo.gerar_thumbnail_longo(
                video_path=video_path,
                timestamp_frame=min(ini_s + 20.0, fim_s - 5.0),
                linha_principal=meta["linha_principal"],
                linha_secundaria=meta["linha_secundaria"],
                output_thumb_path=thumb_out,
            )

            nova_tarefa: dict[str, Any] = {
                "id": f"longo_{vid_id}_1",
                "tipo": "longo",
                "ordem": 1,
                "horario_sugerido": "19:30",
                "nome": re.sub(r"[^A-Za-z0-9 ]", "", meta["title"])[:45].strip(),
                "video_path": video_path.name,
                "title": meta["title"],
                "start": ini_s,
                "end": fim_s,
                "titulo_capa": meta["titulo_capa"],
                "texto_publicacao": meta["texto_publicacao"],
                "hashtags": meta["hashtags"],
                "resumo_topo_seo": meta["resumo_topo_seo"],
                "queries_busca": meta["queries_busca"],
                "tags_seo": meta["tags_seo"],
                "seo_score": meta["seo_score"],
                "packaging_score": meta["packaging_score"],
                "hook_score": meta["hook_score"],
                "capitulos_texto": cap_res["bloco_texto"],
                "capitulos_validos": cap_res["valido"],
                "status": manifesto.STATUS_RENDERIZADO,
                "arquivo_final": f"cortes_prontos/{video_out.name}",
                "thumbnail_path": f"cortes_prontos/{thumb_out.name}",
                "modo": "16x9_longo",
                "nota_afinidade": aval_editorial["nota_afinidade"],
                "categoria_editorial": aval_editorial["categoria_editorial"],
                "justificativa_afinidade": aval_editorial["justificativa_afinidade"],
                "origem_demanda": (
                    {
                        "short_id": demanda_info["melhor_short_id"],
                        "views": demanda_info["melhor_short_views"],
                    }
                    if demanda_info
                    else None
                ),
                "criado_em": datetime.now().isoformat(timespec="seconds"),
            }
            tarefas_atuais = manifesto.carregar()
            tarefas_atuais.append(nova_tarefa)
            manifesto.salvar(tarefas_atuais)
            print(f"✅ Longo [{nova_tarefa['id']}] salvo no manifesto!")
            gerados += 1
        except Exception as e:
            print(f"⚠️ Erro ao processar longo de {video_path.name}: {type(e).__name__}: {e}")

    print(
        f"🏁 Curadoria de longos concluída: {gerados} vídeo(s) longo(s) gerado(s) "
        f"(avaliados: {avaliados}, vetados: {vetados_editorial}, pulados por veto anterior: {pulados_vetados}, pulados por duração <10m: {pulados_duracao})."
    )
    return gerados


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Curadoria e renderização automática de vídeos longos.")
    parser.add_argument("--limite", type=int, default=1, help="Máximo de vídeos longos para gerar por execução.")
    parser.add_argument("--simular", action="store_true", help="Apenas simula a curadoria sem renderizar.")
    parser.add_argument(
        "--min-afinidade",
        type=int,
        default=NOTA_AFINIDADE_MINIMA,
        help=f"Nota mínima de afinidade editorial (0-100) para aprovar vídeo longo (padrão: {NOTA_AFINIDADE_MINIMA}).",
    )
    args = parser.parse_args()
    curar_e_renderizar_longo(
        limite=args.limite,
        simular=args.simular,
        min_afinidade=args.min_afinidade,
    )
