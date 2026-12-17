import argparse
import json
import os
import re
import sys
import unicodedata
import warnings
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
with warnings.catch_warnings():
    warnings.simplefilter("ignore", FutureWarning)
    import google.generativeai as genai

# =====================================================================
# 1. CONFIGURAÇÃO DE DIRETÓRIOS E CONSTANTES
# =====================================================================

import manifesto
import otimizador_youtube_ptbr
import validador_packaging

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
PROMPT_FILE = BASE_DIR / "prompts" / "politica_direta.md"
PADROES_VENCEDORES_FILE = BASE_DIR / "prompts" / "padroes_vencedores.json"
PADROES_VENCEDORES_KWAI_FILE = BASE_DIR / "prompts" / "padroes_vencedores_kwai.json"
KIT_PUBLICACAO_MD_FILE = OUTPUT_DIR / "kit_publicacao.md"
HISTORICO_SRT_FILE = BASE_DIR / "historico_srt_analisados.txt"
ENV_FILE = BASE_DIR / ".env"

HORARIOS_ESTRATEGICOS = ["11:30", "17:30", "20:30"]
MODELO_PADRAO = "gemini-2.5-flash"
NOTA_AFINIDADE_MINIMA = 85
DURACAO_MINIMA_CORTE_SEG = 40.0
PACKAGING_SCORE_MINIMO_REESCRITA = 80
CATEGORIAS_EDITORIAIS_VALIDAS = {
    "UTILIDADE_PUBLICA",
    "ECONOMIA_BOLSO",
    "POLITICA_BRASILIA",
    "DIREITOS_SOCIAIS",
    "GEOPOLITICA_BRASIL",
    "FORA_DO_NICHO",
}


# =====================================================================
# 2. UTILITÁRIOS DE TEMPO, TEXTO E PRÉ-PROCESSAMENTO SRT
# =====================================================================

def srt_time_to_seconds(srt_time: str) -> float:
    """Converte 'HH:MM:SS,mmm' para segundos (float com 3 casas)."""
    srt_time = srt_time.strip().replace(".", ",")
    partes = srt_time.split(",")
    hms = partes[0].split(":")
    ms = int(partes[1]) if len(partes) > 1 else 0
    horas, minutos, segundos = int(hms[0]), int(hms[1]), int(hms[2])
    total = horas * 3600 + minutos * 60 + segundos + (ms / 1000.0)
    return round(total, 3)


def seconds_to_srt_time(seconds: float) -> str:
    """Converte segundos (float) para 'HH:MM:SS,mmm' (para comentários no cortes.py e kit)."""
    if seconds < 0:
        seconds = 0.0
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def limpar_nome_curto(texto: str) -> str:
    """Remove acentos, cedilhas e caracteres especiais para o campo 'nome'."""
    normalizado = unicodedata.normalize("NFKD", texto)
    sem_acentos = "".join(c for c in normalizado if not unicodedata.combining(c))
    limpo = re.sub(r"[^A-Za-z0-9 ]+", "", sem_acentos)
    return re.sub(r"\s+", " ", limpo).strip()


def normalizar_hashtags(hashtags_raw: Any) -> str:
    """Garante exatamente 5 hashtags começando por #PolíticaDireta."""
    if isinstance(hashtags_raw, list):
        tags = [str(t).strip() for t in hashtags_raw if str(t).strip()]
    else:
        tags = [t.strip() for t in str(hashtags_raw or "").split() if t.strip()]

    tags_formatadas = []
    for t in tags:
        if not t.startswith("#"):
            t = f"#{t}"
        tags_formatadas.append(t)

    # Garante #PolíticaDireta na primeira posição
    tags_sem_principal = [
        t for t in tags_formatadas
        if t.lower() not in {"#políticadireta", "#politicadireta"}
    ]
    resultado = ["#PolíticaDireta"] + tags_sem_principal[:4]
    while len(resultado) < 5:
        padroes = ["#Política", "#Brasil", "#Notícias", "#Economia"]
        for p in padroes:
            if p not in resultado and len(resultado) < 5:
                resultado.append(p)
    return " ".join(resultado[:5])


def preparar_srt_com_segundos(conteudo_srt: str) -> str:
    """
    Anota cada linha de timestamp do SRT com o valor exato em segundos (float).
    Isso evita que a LLM erre a conversão matemática de minutos para segundos.
    """
    padrao_tempo = re.compile(
        r"(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})"
    )
    linhas_processadas = []
    for linha in conteudo_srt.splitlines():
        match = padrao_tempo.search(linha)
        if match:
            ini_str, fim_str = match.group(1), match.group(2)
            ini_seg = srt_time_to_seconds(ini_str)
            fim_seg = srt_time_to_seconds(fim_str)
            linhas_processadas.append(
                f"[{ini_seg:.3f}s --> {fim_seg:.3f}s] ({ini_str} --> {fim_str})"
            )
        else:
            linhas_processadas.append(linha)
    return "\n".join(linhas_processadas)


# =====================================================================
# 3. INTEGRAÇÃO COM A API DO GEMINI (SKILL POLÍTICA DIRETA)
# =====================================================================

def configurar_api_gemini() -> None:
    """Carrega a GEMINI_API_KEY do .env ou variável de ambiente."""
    load_dotenv(ENV_FILE)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "COLE_SUA_GEMINI_API_KEY_AQUI":
        print("❌ Chave GEMINI_API_KEY não configurada!")
        print(f"-> Abra o arquivo '{ENV_FILE}' e cole sua chave do Google AI Studio:")
        print("   GEMINI_API_KEY=AIzaSy...")
        sys.exit(1)
    genai.configure(api_key=api_key)


def carregar_diretriz_padroes_vencedores() -> str:
    """
    Lê prompts/padroes_vencedores.json (YouTube) e prompts/padroes_vencedores_kwai.json (Kwai)
    e retorna o bloco unificado de inteligência editorial para retroalimentar a IA.
    """
    blocos: list[str] = []

    if PADROES_VENCEDORES_KWAI_FILE.exists():
        try:
            dados_kwai = json.loads(PADROES_VENCEDORES_KWAI_FILE.read_text(encoding="utf-8"))
            diretriz_kwai = dados_kwai.get("diretriz_retroalimentacao", "").strip()
            if diretriz_kwai and dados_kwai.get("total_auditados", 0) > 0:
                blocos.append(diretriz_kwai)
        except Exception as e:
            print(f"⚠️ Aviso ao carregar padrões vencedores do Kwai: {e}")

    if PADROES_VENCEDORES_FILE.exists():
        try:
            dados = json.loads(PADROES_VENCEDORES_FILE.read_text(encoding="utf-8"))
            diretriz = dados.get("diretriz_retroalimentacao", "").strip()
            if diretriz and dados.get("total_publicos", 0) > 0:
                blocos.append(diretriz)
        except Exception as e:
            print(f"⚠️ Aviso ao carregar padrões vencedores do YouTube: {e}")

    return ("\n\n" + "\n\n".join(blocos) + "\n") if blocos else ""


def extrair_data_e_ano_video(nome_arquivo: str) -> tuple[str, int]:
    """Extrai (data_iso, ano) do prefixo YYYYMMDD_ do arquivo ou usa a data atual."""
    m = re.match(r"^(\d{4})(\d{2})(\d{2})_", Path(nome_arquivo).name)
    if m:
        ano, mes, dia = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 2020 <= ano <= 2035 and 1 <= mes <= 12 and 1 <= dia <= 31:
            return f"{ano:04d}-{mes:02d}-{dia:02d} (ano {ano})", ano
    hoje = datetime.now()
    return f"{hoje:%Y-%m-%d} (ano {hoje.year})", hoje.year


def carregar_prompt(
    video_filename: str,
    max_cortes: int,
    srt_anotado: str,
    data_video: Optional[str] = None,
) -> str:
    """Lê prompts/politica_direta.md e preenche os placeholders {{...}}."""
    if not PROMPT_FILE.exists():
        raise FileNotFoundError(
            f"Prompt editorial não encontrado: {PROMPT_FILE}\n"
            "-> Restaure o arquivo prompts/politica_direta.md."
        )
    texto = PROMPT_FILE.read_text(encoding="utf-8")
    padroes_texto = carregar_diretriz_padroes_vencedores()
    data_ref = data_video or extrair_data_e_ano_video(video_filename)[0]
    substituicoes = {
        "{{VIDEO_FILENAME}}": video_filename,
        "{{DATA_VIDEO}}": data_ref,
        "{{MAX_CORTES}}": str(max_cortes),
        "{{TRANSCRICAO_SRT}}": srt_anotado,
        "{{PADROES_VENCEDORES}}": padroes_texto,
    }
    for chave, valor in substituicoes.items():
        texto = texto.replace(chave, valor)
    return texto.strip()


def _refinar_abertura_cortes_fracos(
    cortes_normalizados: list[dict[str, Any]],
    segmentos: list[dict[str, Any]],
    modelo: Any,
    limiar: int = 80,
    duracao_min: float = DURACAO_MINIMA_CORTE_SEG,
) -> None:
    """
    Ajusta o timestamp `start` via Gemini (em lote único) para cortes aprovados
    cujos primeiros 5-8s abrem em meio de frase, saudação, conector ou preâmbulo tardio.
    """
    if len(segmentos) <= 1:
        return

    candidatos = []
    for idx, c in enumerate(cortes_normalizados):
        if c.get("status") != manifesto.STATUS_PENDENTE:
            continue
        aval = otimizador_youtube_ptbr.validar_abertura_corte_srt(
            c["start"], c.get("title", ""), segmentos
        )
        c["abertura_score"] = aval["score"]
        if aval["score"] >= limiar:
            continue

        janela_segs = [
            s for s in segmentos
            if s["start"] >= max(0.0, c["start"] - 10.0)
            and s["start"] <= (c["end"] - duracao_min)
        ]
        if len(janela_segs) < 2:
            continue
        candidatos.append((idx, c, aval, janela_segs[:25]))

    if not candidatos:
        return

    itens_prompt = [
        {
            "indice": idx,
            "title": c["title"],
            "start_atual": c["start"],
            "end_atual": c["end"],
            "score_abertura_atual": aval["score"],
            "alertas": [f"[{cod}] {msg}" for cod, msg in aval["alertas"]],
            "segmentos_srt_candidatos": [
                f"[{s['start']:.3f}s --> {s['end']:.3f}s] {s['text']}"
                for s in janela_segs
            ],
        }
        for idx, c, aval, janela_segs in candidatos
    ]
    prompt_abertura = (
        "Você é o editor-chefe do canal Política Direta. Os cortes abaixo estão abrindo no meio de frase, "
        "em saudação ou em conector burocrático antes do impacto do título.\n"
        "Escolha um NOVO 'start' copiando LITERALMENTE um dos valores `inicio_s` entre colchetes `[inicio_s --> ...]` "
        "da lista `segmentos_srt_candidatos` de modo que:\n"
        "1. O corte comece numa frase completa, SEM conectores ('Outra proposta...', 'Semana de esforço...', 'Porque...') e SEM saudações ('Oi gente...').\n"
        "2. O tema/impacto do 'title' apareça logo nos primeiros 5 segundos.\n"
        f"3. A duração restante (end_atual - novo_start) seja >= {duracao_min:.0f} segundos.\n"
        "Retorne APENAS um array JSON com objetos {\"indice\": int, \"start\": float}.\n\n"
        f"ITENS:\n{json.dumps(itens_prompt, ensure_ascii=False, indent=2)}"
    )

    try:
        resp = modelo.generate_content(prompt_abertura)
        txt = (resp.text or "").strip()
        if txt.startswith("```"):
            txt = re.sub(r"^```(?:json)?\s*", "", txt)
            txt = re.sub(r"\s*```$", "", txt)
        ajustes = json.loads(txt)
        if isinstance(ajustes, dict) and "cortes" in ajustes:
            ajustes = ajustes["cortes"]
        if not isinstance(ajustes, list):
            return

        mapa_orig = {idx: (c, aval) for idx, c, aval, _ in candidatos}
        for item in ajustes:
            if not isinstance(item, dict) or item.get("indice") not in mapa_orig:
                continue
            idx = item["indice"]
            c, aval_ant = mapa_orig[idx]
            try:
                novo_start_raw = round(float(item["start"]), 3)
            except (KeyError, TypeError, ValueError):
                continue

            novo_start, novo_end, _ = otimizador_youtube_ptbr.ajustar_limites_para_srt(
                novo_start_raw, c["end"], segmentos, duracao_min=duracao_min
            )
            if (novo_end - novo_start) < duracao_min:
                continue
            aval_nova = otimizador_youtube_ptbr.validar_abertura_corte_srt(
                novo_start, c.get("title", ""), segmentos
            )
            if aval_nova["score"] > aval_ant["score"]:
                c["start"] = novo_start
                c["end"] = novo_end
                c["abertura_score"] = aval_nova["score"]
                print(
                    f"   🎬 Abertura 5s ajustada [{c['nome'][:28]}]: "
                    f"start -> {novo_start:.2f}s ({aval_ant['score']}/100 -> {aval_nova['score']}/100)"
                )
    except Exception as e:
        print(f"   ⚠️ Aviso: falha no refinamento de abertura 5s ({e}). Mantendo start original.")


def _refinar_packaging_cortes_baixos(
    cortes_normalizados: list[dict[str, Any]],
    modelo: Any,
    ano_referencia: Optional[int] = None,
    limiar: int = PACKAGING_SCORE_MINIMO_REESCRITA,
) -> None:
    """
    Reescreve via Gemini (em lote único) apenas cortes aprovados com packaging_score < limiar
    ou com anacronismo factual detectado (ex.: 2017 em vídeo de 2026), corrigindo título
    (<= 52 chars base / assunto nos 40 primeiros chars mobile), capa e textos.
    """
    candidatos = []
    for idx, c in enumerate(cortes_normalizados):
        if c.get("status") != manifesto.STATUS_PENDENTE:
            continue
        aval = validador_packaging.avaliar_par(
            c.get("title", ""),
            c.get("titulo_capa", ""),
            ano_referencia=ano_referencia,
        )
        anac_extra: list[tuple[str, str]] = []
        if ano_referencia is not None:
            anac_extra.extend(
                validador_packaging.detectar_datas_anacronicas(
                    c.get("texto_publicacao", ""), ano_referencia
                )
            )
            anac_extra.extend(
                validador_packaging.detectar_datas_anacronicas(
                    c.get("resumo_topo_seo", ""), ano_referencia
                )
            )
        if aval["score"] < limiar or anac_extra:
            candidatos.append((idx, c, aval, anac_extra))

    if not candidatos:
        return

    itens_prompt = [
        {
            "indice": idx,
            "title_atual": c["title"],
            "titulo_capa_atual": c["titulo_capa"],
            "resumo_topo_atual": c.get("resumo_topo_seo", "")[:200],
            "texto_publicacao_atual": c.get("texto_publicacao", "") if anac_extra else "",
            "score_atual": aval["score"],
            "alertas": [f"[{cod}] {msg}" for cod, msg in (aval["alertas"] + anac_extra)],
        }
        for idx, c, aval, anac_extra in candidatos
    ]
    ano_txt = str(ano_referencia) if ano_referencia else "atual"
    prompt_refino = (
        "Você é o editor-chefe do canal Política Direta. Reescreva 'title' e 'titulo_capa' "
        "(e corrija 'resumo_topo_seo'/'texto_publicacao' caso haja alerta de ano anacrônico) "
        "dos cortes abaixo para elevar o score de packaging (CTR) acima de 80/100.\n"
        "Regras obrigatórias:\n"
        "1. 'title' deve ter NO MÁXIMO 52 caracteres (para caber em 60 no desktop com ' #Shorts'), "
        "entregando o assunto/benefício/número principal já nos primeiros 40 caracteres (mobile) e com máx. 2 palavras em CAIXA ALTA.\n"
        "2. Varie a estrutura e EVITE começar com '[Órgão] aprova/discute projeto que...'.\n"
        "3. 'titulo_capa' deve manter um selo em CAIXA ALTA no início (ex: 'BOLSO DO CIDADÃO:', 'UTILIDADE PÚBLICA:', 'COBRANÇA FIRME:') "
        "seguido de frase curta (<= 6 palavras) que NÃO repita palavras relevantes do 'title'.\n"
        f"4. Se houver alerta de data anacrônica para vídeo de {ano_txt} (ex.: erro STT '2017' para regra futura de '{int(ano_txt)+1 if ano_txt.isdigit() else 2027}'), corrija o ano em todos os campos retornados.\n"
        "Retorne APENAS um array JSON com objetos {\"indice\": int, \"title\": str, \"titulo_capa\": str} "
        "(incluindo \"resumo_topo_seo\" e \"texto_publicacao\" apenas quando precisar corrigir ano/data).\n\n"
        f"ITENS:\n{json.dumps(itens_prompt, ensure_ascii=False, indent=2)}"
    )

    try:
        resp = modelo.generate_content(prompt_refino)
        txt = (resp.text or "").strip()
        if txt.startswith("```"):
            txt = re.sub(r"^```(?:json)?\s*", "", txt)
            txt = re.sub(r"\s*```$", "", txt)
        reescritos = json.loads(txt)
        if isinstance(reescritos, dict) and "cortes" in reescritos:
            reescritos = reescritos["cortes"]
        if not isinstance(reescritos, list):
            return

        mapa_orig = {idx: (c, aval, anac_extra) for idx, c, aval, anac_extra in candidatos}
        for item in reescritos:
            if not isinstance(item, dict) or item.get("indice") not in mapa_orig:
                continue
            idx = item["indice"]
            c, aval_ant, anac_extra = mapa_orig[idx]
            novo_title = str(item.get("title") or "").strip()
            nova_capa = str(item.get("titulo_capa") or "").strip()
            if not novo_title or not nova_capa:
                continue
            aval_nova = validador_packaging.avaliar_par(
                novo_title, nova_capa, ano_referencia=ano_referencia
            )
            corrigiu_anac = False
            if anac_extra and ano_referencia is not None:
                novo_resumo = str(item.get("resumo_topo_seo") or c.get("resumo_topo_seo") or "").strip()
                novo_texto = str(item.get("texto_publicacao") or c.get("texto_publicacao") or "").strip()
                anac_depois = (
                    validador_packaging.detectar_datas_anacronicas(novo_resumo, ano_referencia)
                    + validador_packaging.detectar_datas_anacronicas(novo_texto, ano_referencia)
                )
                if len(anac_depois) == 0:
                    c["resumo_topo_seo"] = novo_resumo
                    c["texto_publicacao"] = novo_texto
                    corrigiu_anac = True

            if aval_nova["score"] > aval_ant["score"] or corrigiu_anac:
                c["title"] = novo_title
                c["titulo_capa"] = nova_capa
                seo_res = otimizador_youtube_ptbr.validar_seo_youtube(
                    title=novo_title,
                    descricao_topo=c.get("resumo_topo_seo", ""),
                    queries_busca=c.get("queries_busca", []),
                    tags_seo=c.get("tags_seo", []),
                    eh_longo=False,
                )
                c["seo_score"] = seo_res["score"]
                print(
                    f"   ✨ Packaging refinado [{c['nome'][:28]}]: "
                    f"{aval_ant['score']}/100 -> {aval_nova['score']}/100"
                )
    except Exception as e:
        print(f"   ⚠️ Aviso: falha na retentativa de packaging ({e}). Mantendo versão original.")


def analisar_srt_com_gemini(
    srt_path: Path,
    max_cortes: int = 3,
    modelo_nome: str = MODELO_PADRAO,
    min_afinidade: int = NOTA_AFINIDADE_MINIMA,
    min_duracao: float = DURACAO_MINIMA_CORTE_SEG,
    info_veto: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """
    Envia a transcrição SRT anotada ao Gemini aplicando integralmente
    a diretriz editorial do canal 'Política Direta' (YouTube Shorts e Kwai),
    incluindo o Portão de Afinidade Editorial com poder de veto.
    """
    conteudo_srt = srt_path.read_text(encoding="utf-8", errors="replace")
    segmentos = otimizador_youtube_ptbr.parse_srt_segmentos(conteudo_srt)
    srt_anotado = preparar_srt_com_segundos(conteudo_srt)
    video_filename = srt_path.with_suffix(".mp4").name
    data_video, ano_referencia = extrair_data_e_ano_video(srt_path.name)

    prompt = carregar_prompt(video_filename, max_cortes, srt_anotado, data_video=data_video)

    generation_config = {
        "temperature": 0.3,
        "response_mime_type": "application/json",
    }

    modelo = genai.GenerativeModel(
        model_name=modelo_nome,
        generation_config=generation_config,
    )

    resposta = modelo.generate_content(prompt)
    texto_json = (resposta.text or "").strip()

    if texto_json.startswith("```"):
        texto_json = re.sub(r"^```(?:json)?\s*", "", texto_json)
        texto_json = re.sub(r"\s*```$", "", texto_json)

    dados = json.loads(texto_json)
    if isinstance(dados, dict):
        if info_veto is not None:
            info_veto.clear()
            info_veto.update({
                "vetado": bool(dados.get("vetado", False)),
                "nota_afinidade": dados.get("nota_afinidade"),
                "categoria_editorial": dados.get("categoria_editorial"),
                "motivo_veto": dados.get("motivo_veto") or dados.get("justificativa_afinidade"),
            })
        if "cortes" in dados or bool(dados.get("vetado")):
            cortes_raw = dados.get("cortes", [])
            dados = [] if cortes_raw is None else cortes_raw

    if not isinstance(dados, list):
        raise ValueError(f"Resposta inesperada da API para '{srt_path.name}'.")

    if not dados:
        return []

    # Ordena pela ordem sugerida (1, 2, 3) caso o modelo retorne fora de ordem
    dados_ordenados = sorted(
        dados[:max_cortes],
        key=lambda x: int(x.get("ordem", 99)) if str(x.get("ordem", "")).isdigit() else 99,
    )

    cortes_normalizados = []
    for idx, item in enumerate(dados_ordenados, start=1):
        start_raw = round(float(item["start"]), 3)
        end_raw = round(float(item["end"]), 3)
        if end_raw <= start_raw:
            continue

        start_val, end_val, _ = otimizador_youtube_ptbr.ajustar_limites_para_srt(
            start_raw, end_raw, segmentos, duracao_min=min_duracao
        )
        duracao_seg = round(end_val - start_val, 3)

        horario_padrao = HORARIOS_ESTRATEGICOS[(idx - 1) % len(HORARIOS_ESTRATEGICOS)]
        horario = str(item.get("horario_sugerido") or horario_padrao).strip()
        if horario not in HORARIOS_ESTRATEGICOS:
            horario = horario_padrao

        try:
            nota_afin = max(0, min(100, int(round(float(item.get("nota_afinidade", 80))))))
        except (TypeError, ValueError):
            nota_afin = 80

        categoria = str(item.get("categoria_editorial", "POLITICA_BRASILIA")).strip().upper()
        if categoria not in CATEGORIAS_EDITORIAIS_VALIDAS:
            categoria = "POLITICA_BRASILIA"

        justificativa = str(item.get("justificativa_afinidade", "")).strip()
        aprovado = nota_afin >= min_afinidade and categoria != "FORA_DO_NICHO"
        if duracao_seg < min_duracao:
            aprovado = False
            motivo_dur = (
                f"Duração insuficiente ({duracao_seg:.1f}s < mínimo de {min_duracao:.0f}s) "
                "— nota-relâmpago sem sustentação de retenção."
            )
            justificativa = f"{motivo_dur} {justificativa}".strip() if justificativa else motivo_dur
        title_str = str(item.get("title", "")).strip()
        texto_pub_str = str(item.get("texto_publicacao", "")).strip()

        resumo_topo = str(item.get("resumo_topo_seo") or "").strip()
        if not resumo_topo and texto_pub_str:
            resumo_topo = texto_pub_str.split("\n\n")[0].strip()[:200]

        queries_raw = item.get("queries_busca") or []
        if isinstance(queries_raw, str):
            queries_busca = [q.strip() for q in queries_raw.split(",") if q.strip()][:3]
        elif isinstance(queries_raw, list):
            queries_busca = [str(q).strip() for q in queries_raw if str(q).strip()][:3]
        else:
            queries_busca = []

        seo_res = otimizador_youtube_ptbr.validar_seo_youtube(
            title=title_str,
            descricao_topo=resumo_topo,
            queries_busca=queries_busca,
            tags_seo=item.get("tags_seo"),
            eh_longo=False,
        )
        aval_abertura = otimizador_youtube_ptbr.validar_abertura_corte_srt(
            start_val, title_str, segmentos
        )

        cortes_normalizados.append({
            "horario_sugerido": horario,
            "nome": limpar_nome_curto(str(item.get("nome", f"Corte {idx}"))),
            "video_path": video_filename,
            "title": title_str,
            "start": start_val,
            "end": end_val,
            "titulo_capa": str(item.get("titulo_capa", "")).strip(),
            "texto_publicacao": texto_pub_str,
            "hashtags": normalizar_hashtags(item.get("hashtags")),
            "resumo_topo_seo": resumo_topo,
            "queries_busca": queries_busca,
            "tags_seo": seo_res["tags_limpas"],
            "seo_score": seo_res["score"],
            "abertura_score": aval_abertura["score"],
            "nota_afinidade": nota_afin,
            "categoria_editorial": categoria,
            "justificativa_afinidade": justificativa,
            "status": manifesto.STATUS_PENDENTE if aprovado else manifesto.STATUS_DESCARTADO,
        })

    if cortes_normalizados:
        _refinar_abertura_cortes_fracos(
            cortes_normalizados, segmentos, modelo, duracao_min=min_duracao
        )
        _refinar_packaging_cortes_baixos(
            cortes_normalizados, modelo, ano_referencia=ano_referencia
        )
        for c in cortes_normalizados:
            c["abertura_score"] = otimizador_youtube_ptbr.validar_abertura_corte_srt(
                c["start"], c.get("title", ""), segmentos
            )["score"]
        validador_packaging.imprimir_relatorio_lote(
            cortes_normalizados, ano_referencia=ano_referencia
        )
        abertura_scores = ", ".join(f"{c['abertura_score']}/100" for c in cortes_normalizados)
        seo_scores = ", ".join(f"{c['seo_score']}/100" for c in cortes_normalizados)
        print(f"🎬 Validação Primeiros 5s (SRT): [{abertura_scores}]")
        print(f"🔎 Validação SEO PT-BR (yt-seo): [{seo_scores}]")
    return cortes_normalizados


def resumir_veto_editorial(
    cortes_gerados: list[dict[str, Any]],
    info_veto: Optional[dict[str, Any]] = None,
    min_afinidade: int = NOTA_AFINIDADE_MINIMA,
) -> dict[str, Any]:
    """Consolida nota, categoria e motivo de veto editorial de um vídeo."""
    if not cortes_gerados:
        info = info_veto or {}
        nota_raw = info.get("nota_afinidade", 0)
        try:
            nota = max(0, min(100, int(round(float(nota_raw))))) if nota_raw is not None else 0
        except (TypeError, ValueError):
            nota = 0
        categoria = str(info.get("categoria_editorial") or "FORA_DO_NICHO").strip().upper()
        if categoria not in CATEGORIAS_EDITORIAIS_VALIDAS:
            categoria = "FORA_DO_NICHO"
        motivo = (
            str(info.get("motivo_veto") or info.get("justificativa_afinidade") or "").strip()
            or "Vídeo vetado integralmente pela curadoria editorial (sem afinidade com o canal Política Direta)."
        )
        return {
            "nota_afinidade": nota,
            "categoria_editorial": categoria,
            "motivo": motivo,
        }

    maior_nota = max((int(c.get("nota_afinidade", 0)) for c in cortes_gerados), default=0)
    maior_nota = max(0, min(100, maior_nota))
    categorias = {
        str(c.get("categoria_editorial") or "").strip().upper()
        for c in cortes_gerados
        if c.get("categoria_editorial")
    }
    categoria = (
        "FORA_DO_NICHO"
        if categorias == {"FORA_DO_NICHO"}
        else str(cortes_gerados[0].get("categoria_editorial") or "FORA_DO_NICHO").strip().upper()
    )
    if categoria not in CATEGORIAS_EDITORIAIS_VALIDAS:
        categoria = "FORA_DO_NICHO"
    justificativa = next(
        (
            str(c.get("justificativa_afinidade") or "").strip()
            for c in cortes_gerados
            if str(c.get("justificativa_afinidade") or "").strip()
        ),
        "",
    ) or f"Todos os cortes ficaram abaixo da afinidade mínima editorial ({min_afinidade}/100)."
    return {
        "nota_afinidade": maior_nota,
        "categoria_editorial": categoria,
        "motivo": justificativa,
    }


def atualizar_veto_editorial_video(
    video_path: str,
    cortes_gerados: list[dict[str, Any]],
    min_afinidade: int = NOTA_AFINIDADE_MINIMA,
    info_veto: Optional[dict[str, Any]] = None,
) -> bool:
    """
    Sincroniza temp/videos_vetados.json após a análise editorial de um vídeo.
    Retorna True se o vídeo ficou integralmente vetado (0 cortes aprovados).
    """
    if not cortes_gerados:
        resumo = resumir_veto_editorial([], info_veto=info_veto, min_afinidade=min_afinidade)
        manifesto.registrar_video_vetado(
            video_path,
            motivo=resumo["motivo"],
            origem="analisar_srt",
            nota_afinidade=resumo["nota_afinidade"],
            categoria_editorial=resumo["categoria_editorial"],
        )
        return True

    aprovados = [c for c in cortes_gerados if c.get("status") == manifesto.STATUS_PENDENTE]
    if aprovados:
        manifesto.remover_video_vetado(video_path)
        return False

    resumo = resumir_veto_editorial(
        cortes_gerados, info_veto=info_veto, min_afinidade=min_afinidade
    )
    manifesto.registrar_video_vetado(
        video_path,
        motivo=resumo["motivo"],
        origem="analisar_srt",
        nota_afinidade=resumo["nota_afinidade"],
        categoria_editorial=resumo["categoria_editorial"],
    )
    return True


# =====================================================================
# 4. MANIFESTO (temp/tarefas_corte.json) E KIT DE PUBLICAÇÃO (.MD)
# =====================================================================

def formatar_kit_publicacao_markdown(tarefas: list[dict[str, Any]]) -> str:
    """
    Kit de Publicação (YouTube Shorts e Kwai) no padrão Política Direta,
    com todos os cortes que ainda não foram publicados.
    """
    partes = [
        "# Kit de Publicação — Política Direta (YouTube Shorts & Kwai)\n",
        "> Gerado a partir de `temp/tarefas_corte.json` (cortes com status diferente de `publicado`).\n",
        "---\n",
    ]

    for t in tarefas:
        ts_ini = seconds_to_srt_time(t["start"])
        ts_fim = seconds_to_srt_time(t["end"])
        duracao = round(t["end"] - t["start"], 1)

        partes.append(
            f"### Corte `{t['id']}` (Ordem: {t['ordem']} | Horário Sugerido: {t['horario_sugerido']} "
            f"| Status: {t.get('status', manifesto.STATUS_PENDENTE)})"
        )
        partes.append(f"**{t['title']}** (`{ts_ini} --> {ts_fim}` | `{duracao}s` | Origem: `{t['video_path']}`)\n")
        if t.get("arquivo_final"):
            partes.append(f"* **Arquivo renderizado:** `{t['arquivo_final']}`")
        partes.append(f"* **Título na tela / Capa:** {t.get('titulo_capa', '')}")
        partes.append("* **Texto da publicação:**")

        texto_pub = t.get("texto_publicacao", "").strip()
        for paragrafo in texto_pub.splitlines():
            if paragrafo.strip():
                partes.append(f"> {paragrafo.strip()}")
            else:
                partes.append(">")

        partes.append(f"\n* **Hashtags:** `{t.get('hashtags', '#PolíticaDireta')}`\n")

    return "\n".join(partes)


def gravar_kit_publicacao(tarefas: list[dict[str, Any]]) -> None:
    """Regenera cortes_prontos/kit_publicacao.md com os cortes ativos ainda não publicados."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    abertos = [
        t for t in tarefas
        if t.get("status") not in (
            manifesto.STATUS_PUBLICADO,
            manifesto.STATUS_DESCARTADO,
            manifesto.STATUS_EXPIRADO,
        )
    ]
    KIT_PUBLICACAO_MD_FILE.write_text(
        formatar_kit_publicacao_markdown(abertos),
        encoding="utf-8",
    )


# =====================================================================
# 5. DESCOBERTA E SELEÇÃO DE ARQUIVOS .SRT EM TEMP/
# =====================================================================

def carregar_historico_analisados() -> set[str]:
    if not HISTORICO_SRT_FILE.exists():
        return set()
    return {
        linha.strip()
        for linha in HISTORICO_SRT_FILE.read_text(encoding="utf-8").splitlines()
        if linha.strip()
    }


def registrar_srt_analisado(nome_srt: str) -> None:
    analisados = carregar_historico_analisados()
    if nome_srt not in analisados:
        with HISTORICO_SRT_FILE.open("a", encoding="utf-8") as f:
            f.write(f"{nome_srt}\n")


def listar_srts_em_temp() -> list[Path]:
    if not TEMP_DIR.exists():
        return []
    return sorted(
        (p for p in TEMP_DIR.iterdir() if p.is_file() and p.suffix.lower() == ".srt"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )


def resolver_srt_informado(termo: str) -> Path:
    candidatos = [
        Path(termo),
        TEMP_DIR / termo,
        TEMP_DIR / f"{Path(termo).stem}.srt",
        BASE_DIR / termo,
    ]
    for c in candidatos:
        if c.exists() and c.is_file() and c.suffix.lower() == ".srt":
            return c.resolve()

    correspondencias = [
        p for p in listar_srts_em_temp()
        if termo.lower() in p.name.lower()
    ]
    if len(correspondencias) == 1:
        return correspondencias[0].resolve()
    if len(correspondencias) > 1:
        raise ValueError(
            f"Mais de um arquivo .srt corresponde a '{termo}': "
            + ", ".join(p.name for p in correspondencias)
        )
    raise FileNotFoundError(f"Nenhum arquivo .srt encontrado para: '{termo}'")


def selecionar_srts_interativo(srts: list[Path], analisados: set[str]) -> list[Path]:
    print("===================================================")
    print("       ARQUIVOS .SRT DISPONÍVEIS EM TEMP/          ")
    print("===================================================")
    for idx, p in enumerate(srts, start=1):
        status = "✅ [JÁ ANALISADO]" if p.name in analisados else "🆕 [NOVO]"
        print(f"[{idx:2d}] {status} {p.name}")
    print("===================================================")
    print("Opções:")
    print(" - Digite o número do vídeo (ou vários separados por vírgula, ex: 1,2)")
    print(" - Pressione ENTER para analisar todos os marcados como [NOVO]")
    print("===================================================")

    escolha = input("Sua escolha: ").strip()
    if not escolha:
        novos = [p for p in srts if p.name not in analisados]
        return novos if novos else [srts[0]]

    selecionados = []
    for parte in escolha.split(","):
        parte = parte.strip()
        if parte.isdigit():
            indice = int(parte)
            if 1 <= indice <= len(srts):
                selecionados.append(srts[indice - 1])
    return selecionados


# =====================================================================
# 6. FLUXO PRINCIPAL
# =====================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Analisa arquivos .srt em temp/ via Gemini API com a skill 'politica-direta-cortes', "
            "atualiza TAREFAS_DE_CORTE em cortes.py e gera o Kit de Publicação."
        )
    )
    parser.add_argument(
        "srt",
        nargs="?",
        help="Nome, caminho ou ID do arquivo .srt específico para analisar (opcional).",
    )
    parser.add_argument(
        "--novos",
        action="store_true",
        help="Analisa automaticamente todos os arquivos .srt ainda não analisados em temp/.",
    )
    parser.add_argument(
        "--max-cortes",
        type=int,
        default=3,
        help="Quantidade de cortes por vídeo (padrão: 3 - grade diária 11:30, 17:30, 20:30).",
    )
    parser.add_argument(
        "--modelo",
        default=MODELO_PADRAO,
        help=f"Modelo Gemini a utilizar (padrão: {MODELO_PADRAO}).",
    )
    parser.add_argument(
        "--min-afinidade",
        type=int,
        default=NOTA_AFINIDADE_MINIMA,
        help=f"Nota mínima de afinidade editorial (0-100) para aprovar um corte (padrão: {NOTA_AFINIDADE_MINIMA}).",
    )
    parser.add_argument(
        "--min-duracao",
        type=float,
        default=DURACAO_MINIMA_CORTE_SEG,
        help=f"Duração mínima em segundos para aprovar um corte Short (padrão: {DURACAO_MINIMA_CORTE_SEG:.0f}s).",
    )

    args = parser.parse_args()
    configurar_api_gemini()

    srts_disponiveis = listar_srts_em_temp()
    if not srts_disponiveis and not args.srt:
        print(f"❌ Nenhum arquivo .srt encontrado em '{TEMP_DIR}'.")
        print("-> Execute primeiro: python gerador_srt.py")
        sys.exit(1)

    analisados = carregar_historico_analisados()

    if args.srt:
        try:
            alvos = [resolver_srt_informado(args.srt)]
        except Exception as e:
            print(f"❌ {e}")
            sys.exit(1)
    elif args.novos:
        alvos = [p for p in srts_disponiveis if p.name not in analisados]
        if not alvos:
            print("✅ Todos os arquivos .srt em 'temp/' já foram analisados!")
            sys.exit(0)
    else:
        alvos = selecionar_srts_interativo(srts_disponiveis, analisados)
        if not alvos:
            print("⚠️ Nenhum arquivo válido selecionado.")
            sys.exit(0)

    try:
        tarefas = manifesto.carregar()
    except Exception as e:
        print(f"❌ Não foi possível ler o manifesto: {e}")
        sys.exit(1)

    novos_cortes = 0
    cortes_descartados = 0
    videos_vetados = 0
    print(f"\n🤖 Iniciando curadoria 'Política Direta' com o modelo '{args.modelo}' (afinidade mín.: {args.min_afinidade}/100)...\n")

    for srt_path in alvos:
        print(f"📄 Analisando: {srt_path.name} ...")
        info_veto: dict[str, Any] = {}
        try:
            cortes_gerados = analisar_srt_com_gemini(
                srt_path=srt_path,
                max_cortes=args.max_cortes,
                modelo_nome=args.modelo,
                min_afinidade=args.min_afinidade,
                min_duracao=args.min_duracao,
                info_veto=info_veto,
            )
        except Exception as e:
            print(f" ❌ Erro ao analisar '{srt_path.name}': {e}\n")
            continue

        video_path = srt_path.with_suffix(".mp4").name

        if not cortes_gerados:
            resumo_veto = resumir_veto_editorial(
                [], info_veto=info_veto, min_afinidade=args.min_afinidade
            )
            print(
                f" 🚫 Vídeo vetado pela curadoria editorial "
                f"(afinidade {resumo_veto['nota_afinidade']}/100 | {resumo_veto['categoria_editorial']}): "
                f"{resumo_veto['motivo']}\n"
            )
            atualizar_veto_editorial_video(
                video_path, [], min_afinidade=args.min_afinidade, info_veto=info_veto
            )
            registrar_srt_analisado(srt_path.name)
            videos_vetados += 1
            continue

        tarefas, sobrescritas = manifesto.substituir_cortes_do_video(
            tarefas, video_path, cortes_gerados
        )
        # Salva a cada vídeo: se uma análise posterior falhar, nada se perde.
        manifesto.salvar(tarefas)
        vetado_total = atualizar_veto_editorial_video(
            video_path,
            cortes_gerados,
            min_afinidade=args.min_afinidade,
            info_veto=info_veto,
        )
        if vetado_total:
            videos_vetados += 1
            resumo_veto = resumir_veto_editorial(
                cortes_gerados, info_veto=info_veto, min_afinidade=args.min_afinidade
            )
            print(
                f" 🛡️  Todos os cortes ficaram abaixo da régua editorial "
                f"(afinidade {resumo_veto['nota_afinidade']}/100 | {resumo_veto['categoria_editorial']}): "
                f"{resumo_veto['motivo']} — vídeo registrado em videos_vetados.json."
            )

        if sobrescritas:
            print(
                f" ⚠️ {len(sobrescritas)} corte(s) já renderizado(s) deste vídeo foram "
                "substituídos pela nova análise (os arquivos em cortes_prontos/ foram mantidos)."
            )

        for t in (x for x in tarefas if x["video_path"] == video_path and x["status"] in (manifesto.STATUS_PENDENTE, manifesto.STATUS_DESCARTADO)):
            duracao = round(t["end"] - t["start"], 1)
            afin = t.get("nota_afinidade", "-")
            cat = t.get("categoria_editorial", "-")
            just = t.get("justificativa_afinidade", "")
            if t["status"] == manifesto.STATUS_DESCARTADO:
                print(
                    f"   🚫 Descartado {t['id']} ({duracao}s | afinidade {afin}/100 | {cat}): {t['title']}\n"
                    f"      💬 Motivo: {just or 'Abaixo do corte editorial mínimo'}"
                )
                cortes_descartados += 1
            else:
                print(
                    f"   ✅ Corte {t['id']} ({duracao}s | {t['horario_sugerido']} | afin {afin}/100 | {cat}): {t['nome']}\n"
                    f"      📌 Título: {t['title']}\n"
                    f"      🖼️  Capa  : {t['titulo_capa']}\n"
                    f"      #️⃣  Tags  : {t['hashtags']}"
                )
                novos_cortes += 1

        registrar_srt_analisado(srt_path.name)
        print()

    if not novos_cortes:
        if videos_vetados > 0 or cortes_descartados > 0:
            print("===================================================")
            print(f"🛡️  Portão editorial ativo: {videos_vetados} vídeo(s) vetado(s) | {cortes_descartados} corte(s) descartado(s) por baixa afinidade.")
            print("===================================================")
            sys.exit(0)
        print("⚠️ Nenhuma tarefa de corte foi gerada.")
        sys.exit(1)

    gravar_kit_publicacao(tarefas)
    print("===================================================")
    print(f"🎯 {novos_cortes} corte(s) 'Política Direta' aprovado(s) | 🚫 {cortes_descartados} descartado(s) | 🛑 {videos_vetados} vídeo(s) vetado(s)")
    print(f"📦 Manifesto         : {manifesto.MANIFESTO_FILE}")
    print(f"📋 Kit de Publicação : {KIT_PUBLICACAO_MD_FILE}")
    print("===================================================")
    print("Próximo passo: execute 'python cortes.py' para renderizar os cortes pendentes.")


if __name__ == "__main__":
    main()
