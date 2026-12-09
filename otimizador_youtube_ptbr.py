"""
Otimizador PT-BR para YouTube (`yt-seo` + `yt-chapters` + `yt-script`).

Centraliza validadores e construtores determinísticos em Português do Brasil:
  - `yt-seo`: limpeza/limite de tags (<= 15 tags e <= 480 chars), teste de cobertura
    de queries de busca no título e nas 2 primeiras linhas da descrição.
  - `yt-chapters`: construção e validação estrita das regras de capítulos do YouTube
    (início em 00:00, >= 3 capítulos, >= 10s cada) com compensação do offset real
    da abertura (gancho + cartela + vinheta).
  - `yt-script`: avaliação de hooks de narração neural em PT-BR (especificidade,
    conexão com o público, tensão/impacto, curiosidade e brevidade), penalizando
    aberturas clichês.
"""

import re
import unicodedata
from typing import Any, Optional

STOPWORDS_PT = {
    "a", "as", "o", "os", "um", "uma", "uns", "umas", "de", "da", "do", "das", "dos",
    "em", "no", "na", "nos", "nas", "para", "pra", "por", "pelo", "pela", "com", "sem",
    "que", "e", "ou", "mas", "se", "ao", "aos", "como", "sobre", "mais", "menos", "muito",
    "ja", "so", "seu", "sua", "seus", "suas", "esse", "essa", "este", "esta", "isso",
    "isto", "ele", "ela", "eles", "elas", "voce", "nao", "sim", "vai", "foi", "sao",
    "tem", "ter", "ser", "faz", "fez", "diz", "disse", "apos", "entre", "ate",
    "todo", "toda", "todos", "todas", "qual", "quais", "onde", "quando", "porque",
}

_CLICHES_NARRACAO = (
    "olá",
    "ola ",
    "oi pessoal",
    "seja bem-vindo",
    "bem-vindo ao",
    "você está no política direta",
    "voce esta no politica direta",
    "antes de começar",
    "se inscreva",
    "deixe o like",
    "hoje vamos falar",
)

_TERMOS_CONEXAO_PT = re.compile(
    r"\b(voc[eê]|seu|sua|seus|suas|bolso|sal[aá]rio|trabalhador|fam[ií]lia|aposentado|cidad[aã]o|contribuinte)\b",
    re.I,
)
_TERMOS_TENSAO_PT = re.compile(
    r"\b(custa|custo|perde|perder|trava|travar|risco|amea[cç]a|corte|aumento|imposto|juros|infla[cç][aã]o|crise|alerta|urgente|decis[aã]o|proibido|veto|esc[aâ]ndalo|cobran[cç]a|impacto|pesa)\b",
    re.I,
)
_TERMOS_CURIOSIDADE_PT = re.compile(
    r"\b(por que|porque|como|qual|o que|quem|quando|at[eé]|mas|ningu[eé]m|revela|entenda|veja|descubra|mudou|decidiu)\b",
    re.I,
)
_CONCRETOS_PT = re.compile(
    r"(?:R\$\s*\d[\d.,]*|\b\d[\d.,]*\s?(?:%|bi|bilh[oõ]es|mi|milh[oõ]es|mil|anos?|meses|dias?|horas?)\b|\b20\d{2}\b)",
    re.I,
)
_VAGOS_PT = {
    "incrivel", "chocante", "absurdo", "insano", "loucura", "surreal", "epico",
    "imperdivel", "bombastico", "inacreditavel", "impressionante", "sensacional",
}


def _normalizar_ascii(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode("ascii")
    return sem_acento.lower().strip()


def _tokens_relevantes(texto: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", _normalizar_ascii(texto))
    return [w for w in tokens if len(w) > 2 and w not in STOPWORDS_PT]


def formatar_mmss(segundos: float) -> str:
    """Formata segundos para 'MM:SS' (ou 'H:MM:SS' se >= 1h). Zero vira '00:00'."""
    total = max(0, int(round(segundos)))
    h, resto = divmod(total, 3600)
    m, s = divmod(resto, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def limpar_tags_seo(
    tags_raw: Any,
    max_tags: int = 15,
    max_chars_total: int = 480,
) -> list[str]:
    """
    Normaliza tags de SEO do YouTube:
      - Aceita list[str] ou string separada por vírgula / quebra de linha.
      - Remove '#' inicial e espaços excedentes.
      - Deduplica de forma case-insensitive e sem acento.
      - Respeita teto de `max_tags` e soma total (tags + vírgulas) <= `max_chars_total`.
    """
    if isinstance(tags_raw, str):
        brutas = [p.strip() for p in re.split(r"[,;\n]+", tags_raw) if p.strip()]
    elif isinstance(tags_raw, (list, tuple, set)):
        brutas = [str(p).strip() for p in tags_raw if str(p).strip()]
    else:
        brutas = []

    limpas: list[str] = []
    vistas: set[str] = set()
    chars_acumulados = 0

    for item in brutas:
        tag = re.sub(r"\s+", " ", item.lstrip("#").strip())
        if not tag:
            continue
        if len(tag) > 40:
            tag = tag[:40].rstrip()
        chave = _normalizar_ascii(tag)
        if not chave or chave in vistas:
            continue

        custo_extra = len(tag) + (1 if limpas else 0)
        if len(limpas) >= max_tags or (chars_acumulados + custo_extra) > max_chars_total:
            break

        vistas.add(chave)
        limpas.append(tag)
        chars_acumulados += custo_extra

    return limpas


def validar_seo_youtube(
    title: str,
    descricao_topo: str,
    queries_busca: list[str],
    tags_seo: Any,
    eh_longo: bool = False,
) -> dict[str, Any]:
    """Valida SEO PT-BR (2 primeiras linhas + teste das 3 queries + tags de desambiguação)."""
    topo = (descricao_topo or "").strip()
    tags_limpas = limpar_tags_seo(tags_seo, max_tags=15, max_chars_total=480)
    queries = [str(q).strip() for q in (queries_busca or []) if str(q).strip()][:3]

    superficie = set(_tokens_relevantes(f"{title or ''} {topo[:220]}"))
    queries_cobertas = 0
    for q in queries:
        q_tokens = _tokens_relevantes(q)
        if not q_tokens:
            continue
        hits = sum(1 for tk in q_tokens if tk in superficie)
        minimo_hits = max(1, (len(q_tokens) + 1) // 2)
        if hits >= minimo_hits:
            queries_cobertas += 1

    alertas: list[tuple[str, str]] = []
    if not topo:
        alertas.append(("topo", "resumo_topo_seo vazio — faltam as 2 linhas de busca acima do '...mais'"))
    elif len(topo) > 240:
        alertas.append(("topo", f"resumo_topo_seo com {len(topo)} chars (ideal <= 220 para caber acima da dobra)"))

    min_queries = min(2, len(queries)) if queries else 1
    if queries_cobertas < min_queries:
        alertas.append(("query", f"apenas {queries_cobertas}/{len(queries)} queries cobertas no título/topo"))

    min_tags = 6 if eh_longo else 4
    if len(tags_limpas) < min_tags:
        alertas.append(("tags", f"apenas {len(tags_limpas)} tags_seo válidas (recomendado >= {min_tags})"))

    score = 100
    for cod, _ in alertas:
        if cod == "topo":
            score -= 20
        elif cod == "query":
            score -= 25
        elif cod == "tags":
            score -= 15
    score = max(0, min(100, score))

    return {
        "score": score,
        "tags_limpas": tags_limpas,
        "queries_cobertas": queries_cobertas,
        "total_queries": len(queries),
        "alertas": alertas,
    }


def _parse_ts_seg(ts: Any) -> float:
    if isinstance(ts, (int, float)):
        return float(ts)
    s = str(ts or "").strip().replace(",", ".")
    if not s:
        return 0.0
    partes = s.split(":")
    if len(partes) == 3:
        return int(partes[0]) * 3600 + int(partes[1]) * 60 + float(partes[2])
    if len(partes) == 2:
        return int(partes[0]) * 60 + float(partes[1])
    return float(s)


def construir_e_validar_capitulos(
    capitulos_brutos: list[dict[str, Any]],
    inicio_bloco_seg: float,
    duracao_total_video_seg: float,
    offset_abertura_seg: float,
    titulo_abertura: str = "Abertura e contexto",
) -> dict[str, Any]:
    """
    Converte capítulos brutos para o timeline final do vídeo montado e valida
    as 3 regras obrigatórias do YouTube (00:00 inicial, >= 3 capítulos, >= 10s cada).
    """
    MIN_DUR = 10.0
    candidatos: list[tuple[float, str]] = []

    if offset_abertura_seg >= MIN_DUR:
        candidatos.append((0.0, titulo_abertura.strip() or "Abertura e contexto"))

    for item in capitulos_brutos or []:
        if not isinstance(item, dict):
            continue
        titulo = re.sub(r"\s+", " ", str(item.get("titulo") or "").strip())
        if not titulo:
            continue

        if "offset_seg" in item and item["offset_seg"] is not None:
            t_rel = max(0.0, float(item["offset_seg"]))
        else:
            ts_val = _parse_ts_seg(item.get("timestamp_hhmmss"))
            if ts_val >= inicio_bloco_seg - 5.0:
                t_rel = max(0.0, ts_val - inicio_bloco_seg)
            else:
                t_rel = max(0.0, ts_val)

        t_final = round(offset_abertura_seg + t_rel, 1)
        candidatos.append((t_final, titulo))

    candidatos.sort(key=lambda x: x[0])

    finais: list[dict[str, Any]] = []
    for t_seg, titulo in candidatos:
        if t_seg > duracao_total_video_seg - MIN_DUR:
            continue
        if not finais:
            finais.append({"start_seg": 0.0, "timestamp": "00:00", "titulo": titulo})
            continue
        if t_seg - finais[-1]["start_seg"] < MIN_DUR:
            continue
        finais.append({"start_seg": t_seg, "timestamp": formatar_mmss(t_seg), "titulo": titulo})

    if len(finais) < 3:
        return {
            "valido": False,
            "capitulos": finais,
            "bloco_texto": "",
            "motivo_invalido": f"apenas {len(finais)} capítulo(s) válido(s) (YouTube exige >= 3 com >= 10s cada)",
        }

    bloco_texto = "\n".join(f"{c['timestamp']} {c['titulo']}" for c in finais)
    return {
        "valido": True,
        "capitulos": finais,
        "bloco_texto": bloco_texto,
        "motivo_invalido": None,
    }


def avaliar_hook_narracao_ptbr(texto_narracao: str) -> dict[str, Any]:
    """Avalia a força de gancho de uma narração de abertura em PT-BR (0 a 100)."""
    texto = (texto_narracao or "").strip()
    if not texto:
        return {
            "score": 0,
            "faixa": "FRACO",
            "dimensoes": {
                "ESPECIFICIDADE": 0,
                "CONEXAO_PUBLICO": 0,
                "TENSAO_IMPACTO": 0,
                "CURIOSIDADE": 0,
                "BREVIDADE": 0,
            },
            "ponto_fraco": "ESPECIFICIDADE",
            "alertas": ["narração vazia"],
        }

    palavras = re.findall(r"[A-Za-zÀ-Úà-ú0-9$%.-]+", texto)
    n_palavras = len(palavras)
    norm_txt = _normalizar_ascii(texto)
    alertas: list[str] = []

    # 1. Especificidade (números, valores, nomes próprios)
    concretos = len(_CONCRETOS_PT.findall(texto))
    proprios = sum(1 for p in texto.split()[1:] if p[:1].isupper() and len(p) > 2)
    vagos = sum(1 for p in re.findall(r"[a-z]+", norm_txt) if p in _VAGOS_PT)
    especificidade = max(0, min(100, 35 + concretos * 25 + min(20, proprios * 7) - vagos * 18))

    # 2. Conexão com o público
    n_con = len(_TERMOS_CONEXAO_PT.findall(texto))
    conexao = max(0, min(100, 30 + n_con * 28))

    # 3. Tensão / impacto
    n_ten = len(_TERMOS_TENSAO_PT.findall(texto))
    tensao = max(0, min(100, 28 + n_ten * 22 + (12 if concretos else 0)))

    # 4. Curiosidade (penaliza clichês de abertura)
    n_cur = len(_TERMOS_CURIOSIDADE_PT.findall(texto))
    tem_cliche = any(c in texto.lower() or _normalizar_ascii(c) in norm_txt for c in _CLICHES_NARRACAO)
    curiosidade = 30 + n_cur * 20 + (15 if "?" in texto else 0)
    if tem_cliche:
        curiosidade -= 35
        alertas.append("cliche de abertura detectado (evite 'Olá', 'Você está no Política Direta' ou 'Se inscreva')")
    curiosidade = max(0, min(100, curiosidade))

    # 5. Brevidade (ideal 15 a 40 palavras para ~8-15s de narração)
    if 15 <= n_palavras <= 40:
        brevidade = 100
    elif n_palavras < 15:
        brevidade = max(30, 100 - (15 - n_palavras) * 8)
    else:
        brevidade = max(20, 100 - (n_palavras - 40) * 5)

    dimensoes = {
        "ESPECIFICIDADE": especificidade,
        "CONEXAO_PUBLICO": conexao,
        "TENSAO_IMPACTO": tensao,
        "CURIOSIDADE": curiosidade,
        "BREVIDADE": brevidade,
    }
    vals = list(dimensoes.values())
    score = round(0.6 * (sum(vals) / len(vals)) + 0.4 * min(vals))
    if tem_cliche:
        score = min(score, 54)

    faixa = "FORTE" if score >= 72 else "APROVEITAVEL" if score >= 55 else "FRACO"
    ponto_fraco = min(dimensoes, key=lambda k: dimensoes[k])

    return {
        "score": score,
        "faixa": faixa,
        "dimensoes": dimensoes,
        "ponto_fraco": ponto_fraco,
        "alertas": alertas,
    }


def selecionar_melhor_narracao_ptbr(candidatos: list[str]) -> tuple[str, dict[str, Any]]:
    """Avalia uma lista de narrações candidatas e retorna (melhor_texto, relatorio)."""
    validos = [str(c).strip() for c in (candidatos or []) if str(c).strip()]
    if not validos:
        vazio = avaliar_hook_narracao_ptbr("")
        return "", vazio

    melhor_texto = validos[0]
    melhor_rel = avaliar_hook_narracao_ptbr(melhor_texto)
    for cand in validos[1:]:
        rel = avaliar_hook_narracao_ptbr(cand)
        if rel["score"] > melhor_rel["score"]:
            melhor_texto = cand
            melhor_rel = rel
    return melhor_texto, melhor_rel


_PADRAO_SRT_TEMPO = re.compile(
    r"(\d{1,2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,\.]\d{3})"
)

_PADRAO_SAUDACAO_SRT = re.compile(
    r"^(?:oi[,!\s]+(?:gente|pessoal|galera|amigos|todos)|"
    r"ol[aá][,!\s]|bom\s+dia[,!\s]|boa\s+tarde[,!\s]|boa\s+noite[,!\s]|"
    r"seja(?:m)?\s+bem[- ]vind[oa]s?|voc[eê]\s+est[aá]\s+no\s+pol[ií]tica\s+direta)\b",
    re.I,
)

_PADRAO_CONECTOR_BUROCRATICO_SRT = re.compile(
    r"^(?:outr[oa]\s+(?:proposta|projeto|pauta|assunto|ponto|medida|tema|quest[aã]o|mat[eé]ria)\b|"
    r"(?:em|na)\s+pauta\s+(?:no|na|do|da)\s+(?:plen[aá]rio|c[aâ]mara|senado|comiss[aã]o)\b|"
    r"semana\s+de\s+esfor[cç]o\s+concentrado\b|"
    r"dando\s+sequ[eê]ncia\b|"
    r"passando\s+(?:para|ao|a)\s+(?:pr[oó]ximo|outro)\b|"
    r"tamb[eé]m\s+foi\s+aprovad[oa]\b|"
    r"j[aá]\s+foi\s+aprovad[oa]\b|"
    r"como\s+eu\s+(?:disse|falei|vinha\s+dizendo)\b|"
    r"voltando\s+ao\s+assunto\b|"
    r"agora,\s+[A-ZÀ-Úa-zà-ú]+,\s+a\s+gente\b|"
    r"a\s+gente\s+est[aá]\s+falando\s+sobre\b|"
    r"n[oó]s\s+vamos\s+(?:falar|tratar)\s+(?:agora\s+)?(?:sobre|de)\b|"
    r"e\s+por\s+falar\s+em\b)",
    re.I,
)

_PADRAO_CONTINUACAO_SINTATICA_SRT = re.compile(
    r"^(?:porque|quando|que|e|mas|ent[aã]o|por[eé]m|contudo|todavia|portanto|"
    r"assim|onde|cujo|cuja|a\s+qual|o\s+qual|no\s+qual|na\s+qual|para\s+que|"
    r"afinal\s+de\s+contas|ou\s+seja|isto\s+[eé]|al[eé]m\s+disso|por\s+outro\s+lado|"
    r"nesse\s+sentido|diante\s+disso)\b",
    re.I,
)

_TOKENS_INSTITUCIONAIS_GENERICOS = {
    "camara", "senado", "governo", "congresso", "brasil", "brasilia",
    "projeto", "proposta", "texto", "medida", "lei", "pec", "pl",
    "deputados", "senadores", "ministro", "presidente", "plenário", "plenario",
    "comissao", "debate", "votacao", "aprova", "aprovado", "discute",
}


def parse_srt_segmentos(conteudo_srt: str) -> list[dict[str, Any]]:
    """Extrai segmentos [{'index', 'start', 'end', 'text'}] de um arquivo .srt bruto."""
    segmentos: list[dict[str, Any]] = []
    if not conteudo_srt:
        return segmentos

    linhas = conteudo_srt.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    i = 0
    while i < len(linhas):
        linha = linhas[i].strip()
        m = _PADRAO_SRT_TEMPO.search(linha)
        if not m:
            i += 1
            continue

        ini_seg = round(_parse_ts_seg(m.group(1)), 3)
        fim_seg = round(_parse_ts_seg(m.group(2)), 3)
        i += 1
        textos: list[str] = []
        while i < len(linhas) and linhas[i].strip():
            # Se vier outro timestamp colado sem linha em branco, interrompe
            if _PADRAO_SRT_TEMPO.search(linhas[i]):
                break
            textos.append(linhas[i].strip())
            i += 1

        texto_unido = re.sub(r"\s+", " ", " ".join(textos)).strip()
        if fim_seg > ini_seg and texto_unido:
            segmentos.append({
                "index": len(segmentos),
                "start": ini_seg,
                "end": fim_seg,
                "text": texto_unido,
            })

    return segmentos


def _eh_continuacao_segmento(idx: int, segmentos: list[dict[str, Any]]) -> bool:
    """Indica se o segmento idx parece continuar uma frase anterior interrompida."""
    if idx < 0 or idx >= len(segmentos):
        return False
    texto = segmentos[idx]["text"].lstrip(" \"'(-—–")
    if not texto:
        return False

    if _PADRAO_CONTINUACAO_SINTATICA_SRT.search(texto):
        return True

    if idx > 0:
        prev_txt = segmentos[idx - 1]["text"].rstrip(" \"')")
        prev_terminou_frase = bool(re.search(r"[.!?…:]$", prev_txt))
        comeca_minuscula = texto[0].islower()
        if comeca_minuscula and not prev_terminou_frase:
            return True

    return False


def _segmento_tem_abertura_fraca(idx: int, segmentos: list[dict[str, Any]]) -> bool:
    """Retorna True se o segmento inicia em continuação, saudação ou conector burocrático."""
    if idx < 0 or idx >= len(segmentos):
        return False
    txt = segmentos[idx]["text"].strip()
    if _eh_continuacao_segmento(idx, segmentos):
        return True
    if _PADRAO_SAUDACAO_SRT.search(txt):
        return True
    if _PADRAO_CONECTOR_BUROCRATICO_SRT.search(txt):
        return True
    return False


def ajustar_limites_para_srt(
    start: float,
    end: float,
    segmentos: list[dict[str, Any]],
    duracao_min: float = 40.0,
) -> tuple[float, float, bool]:
    """
    Alinha (start, end) às fronteiras reais do SRT sem decepar palavras ou frases.
    Se o início cair em continuação sintática, saudação ou conector burocrático,
    busca o primeiro segmento limpo próximo mantendo duração >= duracao_min.
    """
    if not segmentos or end <= start:
        return round(start, 3), round(end, 3), False

    # 1. Localiza segmento correspondente a `start`
    idx_start = 0
    encontrado = False
    for i, seg in enumerate(segmentos):
        if seg["start"] <= start < seg["end"]:
            encontrado = True
            # Se caiu no meio/fim do segmento (>1.2s após início), avança ao próximo se couber
            if (start - seg["start"]) > 1.2 and (i + 1) < len(segmentos):
                prox = segmentos[i + 1]
                if (end - prox["start"]) >= duracao_min:
                    idx_start = i + 1
                else:
                    idx_start = i
            else:
                idx_start = i
            break

    if not encontrado:
        idx_start = min(
            range(len(segmentos)),
            key=lambda i: abs(segmentos[i]["start"] - start),
        )

    # 2. Se o segmento escolhido abre mal, avança até achar frase autocontida (máx +18s)
    idx_escolhido = idx_start
    if _segmento_tem_abertura_fraca(idx_start, segmentos):
        achou_frente = False
        for j in range(idx_start + 1, min(len(segmentos), idx_start + 10)):
            if (segmentos[j]["start"] - segmentos[idx_start]["start"]) > 18.0:
                break
            if (end - segmentos[j]["start"]) < duracao_min:
                break
            if not _segmento_tem_abertura_fraca(j, segmentos):
                idx_escolhido = j
                achou_frente = True
                break

        # Fallback: checa 1 segmento para trás se abrir frase completa (<= 5s antes)
        if not achou_frente and idx_start > 0:
            ant = segmentos[idx_start - 1]
            if (segmentos[idx_start]["start"] - ant["start"]) <= 5.0 and not _segmento_tem_abertura_fraca(idx_start - 1, segmentos):
                idx_escolhido = idx_start - 1

    novo_start = float(segmentos[idx_escolhido]["start"])

    # 3. Alinha `end` à fronteira de fechamento de segmento SRT
    novo_end = float(end)
    for k, seg in enumerate(segmentos):
        if seg["start"] < end < seg["end"]:
            if (seg["end"] - end) <= 3.0:
                novo_end = float(seg["end"])
            elif k > 0 and (segmentos[k - 1]["end"] - novo_start) >= duracao_min:
                novo_end = float(segmentos[k - 1]["end"])
            break

    if novo_end <= novo_start:
        novo_start = round(start, 3)
        novo_end = round(end, 3)
        return novo_start, novo_end, False

    novo_start = round(novo_start, 3)
    novo_end = round(novo_end, 3)
    alterado = abs(novo_start - start) > 0.05 or abs(novo_end - end) > 0.05
    return novo_start, novo_end, alterado


def validar_abertura_corte_srt(
    start: float,
    title: str,
    segmentos: list[dict[str, Any]],
    janela_gancho_seg: float = 6.0,
) -> dict[str, Any]:
    """
    Avalia os primeiros 5-8 segundos falados de um corte usando o SRT real.
    Detecta meio de frase, conectores burocráticos, saudações e entrega tardia do tema.
    """
    if not segmentos:
        return {"score": 100, "ok": True, "primeira_fala": "", "alertas": []}

    segs_inicio = [
        s for s in segmentos
        if s["end"] > (start + 0.05) and s["start"] <= (start + janela_gancho_seg)
    ]
    if not segs_inicio:
        idx_prox = min(range(len(segmentos)), key=lambda i: abs(segmentos[i]["start"] - start))
        segs_inicio = [segmentos[idx_prox]]

    primeiro = segs_inicio[0]
    primeira_fala = " ".join(s["text"] for s in segs_inicio).strip()
    segs_8s = [
        s for s in segmentos
        if s["end"] > (start + 0.05) and s["start"] <= (start + 8.0)
    ] or segs_inicio
    fala_8s = " ".join(s["text"] for s in segs_8s).strip()

    alertas: list[tuple[str, str]] = []
    penalidade = 0

    # 1. Meio de palavra ou continuação sintática no segmento inicial
    desalinhado = (start - primeiro["start"]) > 0.35 and start > 0.5
    if desalinhado or _eh_continuacao_segmento(primeiro["index"], segmentos):
        alertas.append((
            "meio-frase",
            f"corte abre no meio de frase/palavra em {start:.2f}s: '{primeiro['text'][:70]}'",
        ))
        penalidade += 35

    # 2. Saudação inicial
    if _PADRAO_SAUDACAO_SRT.search(primeiro["text"].strip()):
        alertas.append((
            "saudacao-inicial",
            f"abertura com saudação ('{primeiro['text'][:55]}') em vez do gancho",
        ))
        penalidade += 30

    # 3. Conector burocrático de telejornal/plenário
    if _PADRAO_CONECTOR_BUROCRATICO_SRT.search(primeiro["text"].strip()):
        alertas.append((
            "conector-burocratico",
            f"abertura em conector/preâmbulo ('{primeiro['text'][:65]}')",
        ))
        penalidade += 30

    # 4. Tema do título demora > 8s para aparecer (quando há múltiplos segmentos)
    if len(segmentos) > 1 and title:
        tokens_titulo = [
            tk for tk in _tokens_relevantes(title)
            if tk not in _TOKENS_INSTITUCIONAIS_GENERICOS
        ]
        nums_titulo = set(re.findall(r"\d+(?:[.,]\d+)?", title))
        tokens_8s = set(_tokens_relevantes(fala_8s))
        nums_8s = set(re.findall(r"\d+(?:[.,]\d+)?", fala_8s))

        # Checa match exato ou prefixo >= 4 chars (para variações flexivas como regula/regulacao)
        cobertos = 0
        for tk in tokens_titulo:
            if tk in tokens_8s or any(
                (len(tk) >= 4 and len(t8) >= 4 and (tk[:4] == t8[:4]))
                for t8 in tokens_8s
            ):
                cobertos += 1
        if nums_titulo & nums_8s:
            cobertos += 1

        if (tokens_titulo or nums_titulo) and cobertos == 0:
            alertas.append((
                "assunto-tardio",
                "o assunto do título não aparece nos primeiros 8s do áudio",
            ))
            penalidade += 25

    score = max(0, min(100, 100 - penalidade))
    return {
        "score": score,
        "ok": score >= 80,
        "primeira_fala": primeira_fala,
        "alertas": alertas,
    }
