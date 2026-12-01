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
