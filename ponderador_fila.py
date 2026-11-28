"""
Módulo de Ponderação e Scoring Dinâmico da Fila de Cortes (YouTube & Kwai).

Avalia cortes renderizados ou agendados considerando:
  1. Afinidade Editorial (linha editorial Política Direta: 0 a 100)
  2. Frescor / Timing (idade do corte em horas)
  3. Temperatura de Pauta / Urgência Política (breaking news, lives, figuras centrais: Lula, Janones, etc.)
  4. Packaging CTR (qualidade da capa e título)

Gera um score dinâmico unificado que permite priorizar cortes quentes
e reorganizar a grade automaticamente.
"""

from datetime import datetime
from typing import Any, Optional

# Pesos e palavras-chave de figuras e temas de alto apelo e urgência política
FIGURAS_ALTO_VALOR = {
    "lula": 35.0,
    "janones": 30.0,
    "bolsonaro": 30.0,
    "alexandre de moraes": 25.0,
    "moraes": 20.0,
    "haddad": 25.0,
    "stf": 20.0,
    "câmara": 15.0,
    "senado": 15.0,
    "motta": 20.0,
    "alcolumbre": 20.0,
    "pacheco": 15.0,
    "arthur lira": 20.0,
    "gleisi": 15.0,
    "tarcisio": 20.0,
}

TERMOS_URGENCIA = {
    "ao vivo": 25.0,
    "live": 25.0,
    "urgente": 20.0,
    "exclusivo": 15.0,
    "agora": 15.0,
    "bomba": 15.0,
    "grave": 15.0,
    "alerta urgente": 20.0,
    "recado direto": 15.0,
    "debate quente": 15.0,
    "denúncia": 15.0,
    "escândalo": 15.0,
}

TERMOS_IMPACTO_BOLSO = {
    "salário": 15.0,
    "aumento": 15.0,
    "inss": 15.0,
    "benefício": 15.0,
    "pé-de-meia": 15.0,
    "bolsa família": 15.0,
    "imposto": 15.0,
    "juros": 15.0,
    "isenção": 15.0,
}


def calcular_idade_horas(tarefa: dict[str, Any], agora: Optional[datetime] = None) -> float:
    """Calcula a idade do corte em horas com base em criado_em."""
    agora = agora or datetime.now()
    criado_em = tarefa.get("criado_em")
    if not criado_em:
        return 48.0  # Fallback neutro para cortes legados
    try:
        dt = datetime.fromisoformat(criado_em.replace("Z", ""))
        return max(0.0, (agora - dt).total_seconds() / 3600.0)
    except Exception:
        return 48.0


def calcular_temperatura_pauta(tarefa: dict[str, Any]) -> float:
    """
    Calcula a temperatura de pauta (0 a 100) baseada no impacto político,
    presença de figuras centrais (Lula, Janones, etc.) e termos de urgência/ao vivo.
    """
    campos_texto = " ".join([
        str(tarefa.get("title", "")),
        str(tarefa.get("titulo_capa", "")),
        str(tarefa.get("nome", "")),
        str(tarefa.get("texto_publicacao", "")),
        str(tarefa.get("video_path", "")),
        str(tarefa.get("justificativa_afinidade", "")),
        str(tarefa.get("hashtags", "")),
    ]).lower()

    score_temp = 50.0  # Temperatura base neutra

    # 1. Bônus por figuras de alto impacto (acumula até no máx +35)
    bonus_figuras = 0.0
    for figura, peso in FIGURAS_ALTO_VALOR.items():
        if figura in campos_texto:
            bonus_figuras = max(bonus_figuras, peso)
    score_temp += bonus_figuras

    # 2. Bônus por termos de urgência / breaking news / live (acumula até no máx +25)
    bonus_urgencia = 0.0
    for termo, peso in TERMOS_URGENCIA.items():
        if termo in campos_texto:
            bonus_urgencia = max(bonus_urgencia, peso)
    score_temp += bonus_urgencia

    # 3. Bônus por economia real e impacto no bolso do trabalhador (+15)
    for termo, peso in TERMOS_IMPACTO_BOLSO.items():
        if termo in campos_texto:
            score_temp += 5.0
            break

    # 4. Bonificação especial para dobradinha quente (ex: Lula + Janones)
    if "lula" in campos_texto and "janones" in campos_texto:
        score_temp += 15.0

    return min(100.0, max(0.0, score_temp))


def calcular_frescor(idade_horas: float) -> float:
    """
    Calcula a nota de frescor (0 a 100).
    - Primeiras 12 horas: 95 a 100 pts.
    - 24 horas: ~82 pts.
    - 48 horas: ~64 pts.
    - Acima de 72 horas: decai progressivamente.
    """
    return max(10.0, 100.0 - (idade_horas * 0.75))


def calcular_score_dinamico(
    tarefa: dict[str, Any],
    agora: Optional[datetime] = None
) -> float:
    """
    Calcula o score dinâmico unificado (0 a 100):
      - Afinidade Editorial: 35%
      - Temperatura de Pauta / Urgência: 25%
      - Frescor Temporal: 25%
      - Packaging CTR: 15%
    """
    agora = agora or datetime.now()
    
    # 1. Afinidade (padrão 80 se legado)
    afin = float(tarefa.get("nota_afinidade") if tarefa.get("nota_afinidade") is not None else 80.0)
    
    # 2. Temperatura / Urgência Política (0 a 100)
    temp = calcular_temperatura_pauta(tarefa)
    
    # 3. Frescor (0 a 100)
    idade_h = calcular_idade_horas(tarefa, agora=agora)
    frescor = calcular_frescor(idade_h)
    
    # 4. Packaging CTR (padrão 85 se legado)
    pack = float(tarefa.get("packaging_score") if tarefa.get("packaging_score") is not None else 85.0)
    
    # Fórmula ponderada
    score_final = (afin * 0.35) + (temp * 0.25) + (frescor * 0.25) + (pack * 0.15)
    
    return round(score_final, 2)


def rankear_tarefas(
    tarefas: list[dict[str, Any]],
    agora: Optional[datetime] = None
) -> list[dict[str, Any]]:
    """
    Ordena uma lista de tarefas pelo score dinâmico decrescente,
    anotando o campo '_score_dinamico' e '_temperatura' em cada item.
    """
    agora = agora or datetime.now()
    for t in tarefas:
        t["_temperatura"] = calcular_temperatura_pauta(t)
        t["_score_dinamico"] = calcular_score_dinamico(t, agora=agora)
        
    return sorted(tarefas, key=lambda x: x["_score_dinamico"], reverse=True)


if __name__ == "__main__":
    import json
    import os
    
    manifesto_path = "temp/tarefas_corte.json"
    if os.path.exists(manifesto_path):
        with open(manifesto_path, "r", encoding="utf-8") as f:
            dados = json.load(f)
            
        pendentes = [
            t for t in dados
            if t.get("status") in ["renderizado", "publicado"]
            and t.get("categoria_editorial") != "FORA_DO_NICHO"
        ]
        
        ranqueadas = rankear_tarefas(pendentes)
        print(f"\n--- TOP 10 CORTES POR SCORE DINÂMICO ({len(ranqueadas)} avaliados) ---")
        for idx, t in enumerate(ranqueadas[:10], start=1):
            cid = t.get("id")
            tit = t.get("title") or t.get("nome")
            score = t.get("_score_dinamico")
            temp = t.get("_temperatura")
            afin = t.get("nota_afinidade")
            data = str(t.get("criado_em", ""))[:16]
            print(f"[{idx:02d}] {cid} | Score: {score:>5.1f} (Temp: {temp:>4.1f}, Afin: {str(afin):>3}) | {data} | {tit[:45]}")
