"""
Validador de Packaging (Título + Capa) em PT-BR para YouTube Shorts e Kwai.

Inspirado no linter 'yt-package/title.py', adaptado para Português do Brasil:
  - Verifica se Título e Título de Capa são COMPLEMENTARES (sem repetir as mesmas palavras).
  - Checa truncamento em feed mobile (40 chars) e busca desktop (60 chars).
  - Controla excesso de CAIXA ALTA, palavras genéricas/vagas e tamanho da capa.
  - Valoriza números concretos (R$, %, datas), nomes próprios e perguntas abertas.
"""

import re
import unicodedata
from typing import Any, Optional

DESKTOP_LIMITE_TOTAL = 60
SHORTS_SUFIXO_LEN = 8  # " #Shorts"
DESKTOP_IDEAL = DESKTOP_LIMITE_TOTAL - SHORTS_SUFIXO_LEN  # 52 chars base -> <= 60 com " #Shorts"
MOBILE_HEAD = 40
LIMITE_SHORTS = 92  # Deixa margem para " #Shorts" (8 chars) caber nos 100 do YouTube

_PREAMBULO_INSTITUCIONAL_TITULO = {
    "camara", "senado", "governo", "congresso", "comissao", "plenario",
    "aprova", "discute", "debate", "avanca", "vota", "analisa", "anuncia",
    "projeto", "proposta", "texto", "medida", "novas", "regras", "regra",
    "brasil", "brasilia", "pais", "hoje", "agora",
}

_PADRAO_MOLDE_REPETITIVO = re.compile(
    r"^(?:c[aâ]mara|senado|governo|congresso|comiss[aã]o|plen[aá]rio)\s+"
    r"(?:aprova|discute|debate|avan[cç]a|vota|analisa|anuncia)\s+"
    r"(?:projeto|proposta|texto|medida|novas?\s+regras?)\b",
    re.I,
)

_TERMOS_CONCRETO_IMPACTO = re.compile(
    r"\b(sal[aá]rio|imposto|impostos|gratuit[oa]|gr[aá]tis|folga|folgas|bolso|"
    r"corte|aumento|multa|isent[oa]|isen[cç][aã]o|garantid[oa]|taxa|proibid[oa]|"
    r"emprego|empregos|cr[eé]dito|juros|aposentadoria|inss|pix|desconto|"
    r"aux[ií]lio|renda|piso|reajuste|dinheiro|conta|pagar|custa)\b",
    re.I,
)

_CUES_FUTURO_REGRA = re.compile(
    r"\b(a\s+partir\s+de|em\s+vigor|entra\s+em\s+vigor|passa\s+a\s+valer|"
    r"vai\s+valer|novo\s+imposto|nova\s+regra|reforma\s+tribut[aá]ria|"
    r"imposto\s+seletivo|ter[aá]|haver[aá]|funcion[aá]r?[aá]|"
    r"n[aã]o\s+h[aá]\s+aumento|previst[oa]\s+para|or[cç]amento|"
    r"transi[cç][aã]o|come[cç]a\s+em|cobran[cç]a\s+d[eo]ss?[ae])\b",
    re.I,
)

_CUES_HISTORICO_IMEDIATO = re.compile(
    r"(?:desde|aprovad[oa]\s+em|criad[oa]\s+em|promulgad[oa]\s+em|"
    r"lei\s+de|reforma\s+(?:trabalhista\s+)?de|emenda\s+de|entre\s+\d{4}\s+e)\s*$",
    re.I,
)

_PENALIDADES_PACKAGING = {
    "tamanho": 25,
    "desktop": 22,
    "mobile-head": 14,
    "duplicado": 18,
    "data-anacronica": 28,
    "molde-repetitivo": 10,
    "sem-concreto": 10,
    "caps": 12,
    "vago": 14,
    "capa-longa": 10,
}

STOPWORDS_PT = {
    "a", "as", "o", "os", "um", "uma", "uns", "umas", "de", "da", "do", "das", "dos",
    "em", "no", "na", "nos", "nas", "para", "pra", "por", "pelo", "pela", "com", "sem",
    "que", "e", "ou", "mas", "se", "ao", "aos", "como", "sobre", "mais", "menos", "muito",
    "ja", "so", "seu", "sua", "seus", "suas", "esse", "essa", "este", "esta", "isso",
    "isto", "ele", "ela", "eles", "elas", "voce", "nao", "sim", "vai", "foi", "sao",
    "esta", "tem", "ter", "ser", "faz", "fez", "diz", "disse", "apos", "entre", "ate",
    "todo", "toda", "todos", "todas", "pais", "brasil", "video", "corte", "shorts",
}

VAGAS_PT = {
    "incrivel", "chocante", "absurdo", "insano", "loucura", "surreal", "epico",
    "imperdivel", "bombastico", "inacreditavel", "impressionante", "sensacional",
}


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return sem_acento.lower()


def _palavras_relevantes(texto: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", _normalizar(texto))
    return [w for w in tokens if len(w) > 2 and w not in STOPWORDS_PT]


def _extrair_corpo_capa(titulo_capa: str) -> str:
    """Remove o selo inicial (ex: 'UTILIDADE PÚBLICA:') para medir apenas a frase da capa."""
    return re.sub(r"^[A-ZÀ-Ú\s]{3,28}:\s*", "", titulo_capa.strip()).strip(" '\"")


def detectar_datas_anacronicas(texto: str, ano_referencia: int) -> list[tuple[str, str]]:
    """
    Detecta anos passados (ex.: 2017 em vídeo de 2026) usados com verbos ou regras de futuro,
    sinalizando possível erro fonético de transcrição (STT) como 2017 <-> 2027.
    """
    txt = (texto or "").strip()
    if not txt or ano_referencia < 2020:
        return []

    alertas: list[tuple[str, str]] = []
    anos_vistos: set[int] = set()
    for match in re.finditer(r"\b(20\d{2})\b", txt):
        ano = int(match.group(1))
        if ano < 2010 or ano > (ano_referencia - 2) or ano in anos_vistos:
            continue

        ini = match.start()
        fim = match.end()
        prefixo_imediato = txt[max(0, ini - 38):ini]
        if _CUES_HISTORICO_IMEDIATO.search(prefixo_imediato):
            continue

        janela = txt[max(0, ini - 80):min(len(txt), fim + 80)]
        if _CUES_FUTURO_REGRA.search(janela):
            anos_vistos.add(ano)
            alertas.append((
                "data-anacronica",
                f"ano {ano} parece anacrônico para vídeo de {ano_referencia} (possível erro STT para {ano_referencia + 1}?)",
            ))

    return alertas


def avaliar_par(
    title: str,
    titulo_capa: Optional[str] = None,
    incluir_sufixo_shorts: bool = True,
    ano_referencia: Optional[int] = None,
) -> dict[str, Any]:
    """
    Avalia a qualidade de CTR do par (title, titulo_capa) e retorna:
    {score (0-100), chars, chars_yt, alertas [(codigo, msg)], pontos_fortes [msg]}.
    """
    t = (title or "").strip()
    n = len(t)
    tem_tag_shorts = "#shorts" in t.lower()
    chars_yt = n + (SHORTS_SUFIXO_LEN if (incluir_sufixo_shorts and not tem_tag_shorts) else 0)
    alertas: list[tuple[str, str]] = []
    pontos_fortes: list[str] = []

    # 1. Tamanho do título (desktop <= 60 chars contando " #Shorts")
    if n > LIMITE_SHORTS:
        alertas.append(("tamanho", f"{n} chars — excede margem segura de {LIMITE_SHORTS} (+ '#Shorts' <= 100)"))
    elif chars_yt > DESKTOP_LIMITE_TOTAL:
        extra_msg = f" (+8 '#Shorts' = {chars_yt})" if (incluir_sufixo_shorts and not tem_tag_shorts) else ""
        alertas.append((
            "desktop",
            f"{n} chars{extra_msg} — excede {DESKTOP_LIMITE_TOTAL} chars na busca desktop (alvo <= {DESKTOP_IDEAL})",
        ))
    else:
        pontos_fortes.append(f"{chars_yt} chars totais (cabe inteiro na busca desktop)")

    # 1b. Cabeça mobile (assunto concreto nos primeiros 40 caracteres)
    if n > MOBILE_HEAD:
        cabeca = t[:MOBILE_HEAD]
        if n > MOBILE_HEAD and t[MOBILE_HEAD - 1].isalnum() and t[MOBILE_HEAD].isalnum():
            cabeca = re.sub(r"\S+$", "", cabeca).strip()
        tokens_cabeca = [
            w for w in _palavras_relevantes(cabeca)
            if w not in _PREAMBULO_INSTITUCIONAL_TITULO
        ]
        tem_num_cabeca = bool(re.search(r"\d", cabeca))
        if not tem_num_cabeca and len(tokens_cabeca) < 2:
            alertas.append((
                "mobile-head",
                f"assunto/benefício principal fica após os {MOBILE_HEAD} primeiros chars no feed mobile",
            ))

    # 2. Molde repetitivo institucional
    if _PADRAO_MOLDE_REPETITIVO.search(t):
        alertas.append((
            "molde-repetitivo",
            "evite repetir '[Órgão] + [verbo] + [projeto/proposta]'; comece pelo benefício, número ou conflito",
        ))

    # 3. Excesso de CAIXA ALTA
    palavras_caps = [w.strip(".,!?:;'\"()") for w in t.split() if len(w.strip(".,!?:;'\"()")) > 2]
    caps = [w for w in palavras_caps if w.isupper() and w not in _SIGLAS_PERMITIDAS]
    if len(caps) > 3:
        alertas.append(("caps", f"{len(caps)} palavras em CAIXA ALTA — use no máximo 2 para destaque"))
    elif 1 <= len(caps) <= 2:
        pontos_fortes.append(f"ênfase equilibrada ({len(caps)} palavra(s) em caixa alta)")

    # 4. Palavras vagas/clickbait vazio
    vagas = [w for w in re.findall(r"[a-z]+", _normalizar(t)) if w in VAGAS_PT]
    if vagas:
        alertas.append(("vago", f"termo genérico ({', '.join(sorted(set(vagas)))}) — troque por dado concreto"))

    # 5. Números / concretude / pergunta
    nums = re.findall(r"(?:R\$\s*)?\d[\d.,]*%?", t)
    if nums:
        pontos_fortes.append(f"traz dado concreto ({', '.join(nums[:2])})")
    if t.endswith("?"):
        pontos_fortes.append("usa pergunta aberta que gera curiosidade")
    if not nums and not t.endswith("?") and not _TERMOS_CONCRETO_IMPACTO.search(t):
        alertas.append((
            "sem-concreto",
            "falta número, data, pergunta ou consequência prática no bolso/rotina",
        ))

    # 6. Coerência temporal (quando ano de referência é informado)
    if ano_referencia is not None:
        alertas.extend(detectar_datas_anacronicas(t, ano_referencia))

    # 7. Complementaridade Título vs Capa (principal regra do yt-package)
    if titulo_capa:
        corpo_capa = _extrair_corpo_capa(titulo_capa)
        tw = set(_palavras_relevantes(t))
        hw = set(_palavras_relevantes(corpo_capa))
        compartilhadas = tw & hw

        taxa_overlap = (len(compartilhadas) / len(hw)) if hw else 0.0
        if len(compartilhadas) >= 2 and taxa_overlap >= 0.40:
            alertas.append((
                "duplicado",
                f"capa repete o título em ({', '.join(sorted(compartilhadas))}) — capa deve complementar, não repetir",
            ))
        else:
            pontos_fortes.append("título e capa são complementares (sem redundância)")

        qtd_palavras_capa = len(re.findall(r"[a-zA-ZÀ-Úà-ú0-9]+", corpo_capa))
        if qtd_palavras_capa > 8:
            alertas.append(("capa-longa", f"frase da capa tem {qtd_palavras_capa} palavras (ideal <= 6–7 para leitura rápida)"))
        elif qtd_palavras_capa > 0:
            pontos_fortes.append(f"capa curta e legível ({qtd_palavras_capa} palavras)")

    penalidade = sum(_PENALIDADES_PACKAGING.get(cod, 14) for cod, _ in alertas)
    bonus = min(9, 3 * len(pontos_fortes))
    score = max(0, min(100, 90 - penalidade + bonus))
    return {
        "title": t,
        "chars": n,
        "chars_yt": chars_yt,
        "score": score,
        "alertas": alertas,
        "pontos_fortes": pontos_fortes,
    }


def imprimir_relatorio_lote(
    cortes: list[dict[str, Any]],
    ano_referencia: Optional[int] = None,
) -> None:
    """Imprime um resumo compacto do score de packaging (CTR) dos cortes analisados."""
    print("🎯 Validação de Packaging (Título × Capa — yt-package PT-BR):")
    for c in cortes:
        r = avaliar_par(
            c.get("title", ""),
            c.get("titulo_capa", ""),
            ano_referencia=ano_referencia,
        )
        c["packaging_score"] = r["score"]
        selo = "🟢" if r["score"] >= 80 else "🟡" if r["score"] >= 65 else "🔴"
        print(
            f"   {selo} [{c.get('horario_sugerido', '--:--')}] Score {r['score']:>3}/100 "
            f"({r['chars']}ch / yt={r['chars_yt']}ch) | {c.get('title', '')[:58]}"
        )
        for cod, msg in r["alertas"]:
            print(f"       ⚠️  [{cod}] {msg}")


LIMITE_LONGO = 100
LONGO_DESKTOP_IDEAL = 60

_SIGLAS_PERMITIDAS = {
    "STF", "PGR", "PEC", "INSS", "MEI", "PIX", "EAD", "CPF", "SUS", "AGU", "EBC",
    "ONU", "COP", "CPI", "BNDES", "IBGE", "PIB", "BC", "PF", "PM", "DF", "RJ",
    "SP", "MG", "RS", "EUA", "PL", "MP",
}


_TERMOS_SENSACIONALISTAS_THUMB = (
    "urgente",
    "ao vivo",
    "exclusivo",
    "alerta",
)


def avaliar_packaging_longo(
    title: str,
    linha_principal: str,
    linha_secundaria: str,
    selo_destaque: str = "",  # legado, ignorado (thumbnail usa a logo do canal)
    ano_referencia: Optional[int] = None,
) -> dict[str, Any]:
    """Avalia a qualidade de CTR do par (title × thumbnail 16:9) para vídeos longos."""
    t = (title or "").strip()
    n = len(t)
    alertas: list[tuple[str, str]] = []
    pontos_fortes: list[str] = []

    if n > LIMITE_LONGO:
        alertas.append(("tamanho", f"{n} chars — excede limite de {LIMITE_LONGO} chars"))
    elif n > LONGO_DESKTOP_IDEAL:
        alertas.append(("desktop", f"{n} chars — busca desktop pode truncar após ~{LONGO_DESKTOP_IDEAL} chars"))
    else:
        pontos_fortes.append(f"{n} chars (cabe inteiro na busca desktop)")

    palavras_caps = [w.strip(".,!?:;'\"()") for w in t.split() if len(w.strip(".,!?:;'\"()")) > 2]
    caps = [w for w in palavras_caps if w.isupper() and w not in _SIGLAS_PERMITIDAS]
    if len(caps) > 2:
        alertas.append(("caps", f"{len(caps)} palavras em CAIXA ALTA — use no máximo 2 para destaque"))
    elif 1 <= len(caps) <= 2:
        pontos_fortes.append(f"ênfase equilibrada ({len(caps)} palavra(s) em caixa alta)")

    vagas = [w for w in re.findall(r"[a-z]+", _normalizar(t)) if w in VAGAS_PT]
    if vagas:
        alertas.append(("vago", f"termo genérico ({', '.join(sorted(set(vagas)))}) — troque por dado concreto"))

    nums = re.findall(r"(?:R\$\s*)?\d[\d.,]*%?", t)
    if nums:
        pontos_fortes.append(f"traz dado concreto ({', '.join(nums[:2])})")
    if t.endswith("?"):
        pontos_fortes.append("usa pergunta aberta que gera curiosidade")

    if ano_referencia is not None:
        alertas.extend(detectar_datas_anacronicas(t, ano_referencia))

    texto_thumb = f"{(linha_principal or '').strip()} {(linha_secundaria or '').strip()}".strip()
    if texto_thumb:
        tw = set(_palavras_relevantes(t))
        hw = set(_palavras_relevantes(texto_thumb))
        compartilhadas = tw & hw
        taxa_overlap = (len(compartilhadas) / len(hw)) if hw else 0.0
        if len(compartilhadas) >= 2 and taxa_overlap >= 0.40:
            alertas.append((
                "duplicado",
                f"thumbnail repete o título em ({', '.join(sorted(compartilhadas))}) — capa deve complementar",
            ))
        else:
            pontos_fortes.append("título e thumbnail são complementares")

        qtd_palavras = len(re.findall(r"[a-zA-ZÀ-Úà-ú0-9]+", texto_thumb))
        if qtd_palavras > 7:
            alertas.append(("thumb-longa", f"thumbnail tem {qtd_palavras} palavras (ideal <= 6 para leitura no feed)"))
        elif qtd_palavras >= 2:
            pontos_fortes.append(f"thumbnail curta e legível ({qtd_palavras} palavras)")

        vagas_thumb = [w for w in re.findall(r"[a-z]+", _normalizar(texto_thumb)) if w in VAGAS_PT]
        if vagas_thumb:
            alertas.append(("vago-thumb", f"termo genérico na thumbnail ({', '.join(sorted(set(vagas_thumb)))})"))

        texto_thumb_norm = _normalizar(texto_thumb)
        sensac = [
            termo for termo in _TERMOS_SENSACIONALISTAS_THUMB
            if re.search(rf"\b{re.escape(termo)}\b", texto_thumb_norm)
        ]
        if sensac:
            alertas.append((
                "sensacionalismo",
                f"termo sensacionalista na thumbnail ({', '.join(sensac)}) — a capa já usa a logo do canal",
            ))

    score = max(0, min(100, 92 - 14 * len(alertas) + 4 * len(pontos_fortes)))
    return {
        "title": t,
        "chars": n,
        "score": score,
        "alertas": alertas,
        "pontos_fortes": pontos_fortes,
    }


def selecionar_melhor_packaging_longo(
    opcoes: list[dict[str, Any]],
    ano_referencia: Optional[int] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Seleciona a opção de (title × thumbnail) com maior score de packaging longo."""
    if not opcoes:
        raise ValueError("Lista de opções de packaging longo está vazia.")

    melhor_opcao = opcoes[0]
    melhor_aval = avaliar_packaging_longo(
        melhor_opcao.get("title", ""),
        melhor_opcao.get("linha_principal", ""),
        melhor_opcao.get("linha_secundaria", ""),
        melhor_opcao.get("selo_destaque", ""),
        ano_referencia=ano_referencia,
    )
    for op in opcoes[1:]:
        aval = avaliar_packaging_longo(
            op.get("title", ""),
            op.get("linha_principal", ""),
            op.get("linha_secundaria", ""),
            op.get("selo_destaque", ""),
            ano_referencia=ano_referencia,
        )
        if aval["score"] > melhor_aval["score"]:
            melhor_opcao = op
            melhor_aval = aval
    return melhor_opcao, melhor_aval
