"""
Módulo de Reagendamento Inteligente do YouTube via YouTube Data API v3.

Permite inspecionar vídeos agendados no YouTube com data/hora futura e:
  1. Comparar os scores dinâmicos dos vídeos já agendados com cortes novos recém-renderizados.
  2. Identificar oportunidades de troca (swap): se um corte novo tiver urgência/temperatura
     muito superior (ex: breaking news, live do Lula e Janones), puxa o corte quente
     para o próximo slot nobre (ex: hoje 17:30 ou 20:30) e empurra o corte frio
     para frente usando a chamada oficial `videos.update(status.publishAt)`.
  3. Atualizar o manifesto atômico local mantendo a sincronia perfeita.
"""

import argparse
import sys
from datetime import datetime, timedelta
from typing import Any, Optional

import googleapiclient.errors

import agendador
import manifesto
import ponderador_fila
from agendador import brt_para_utc_iso
from publicar_youtube import obter_servico_youtube


def parsear_data_brt(dt_str: Optional[str]) -> Optional[datetime]:
    """Converte string de data no manifesto para datetime."""
    if not dt_str:
        return None
    try:
        return datetime.strptime(dt_str, "%Y-%m-%d %H:%M")
    except ValueError:
        pass
    try:
        dt_utc = datetime.strptime(dt_str, "%Y-%m-%dT%H:%M:%SZ")
        return dt_utc - timedelta(hours=3)
    except ValueError:
        pass
    return None


def obter_agendados_futuros(tarefas: list[dict[str, Any]], agora: Optional[datetime] = None) -> list[dict[str, Any]]:
    """Filtra tarefas que possuem vídeo no YouTube agendado para o futuro."""
    agora = agora or datetime.now()
    futuros = []
    for t in tarefas:
        yt_id = t.get("youtube_video_id")
        if not yt_id:
            continue
        dt_brt = parsear_data_brt(t.get("agendado_para_brt") or t.get("agendado_para_utc"))
        if dt_brt and dt_brt > agora:
            t["_dt_agendado_brt"] = dt_brt
            futuros.append(t)
    futuros.sort(key=lambda x: x["_dt_agendado_brt"])
    return futuros


def atualizar_horario_youtube(youtube, video_id: str, novo_iso_utc: str) -> bool:
    """
    Atualiza o campo `publishAt` de um vídeo privado agendado via API.
    Consome apenas 50 unidades de cota do YouTube.
    """
    try:
        req = youtube.videos().update(
            part="status",
            body={
                "id": video_id,
                "status": {
                    "privacyStatus": "private",
                    "publishAt": novo_iso_utc,
                },
            },
        )
        req.execute()
        return True
    except googleapiclient.errors.HttpError as e:
        print(f"❌ Erro ao reagendar vídeo {video_id} no YouTube: {e}")
        return False


def reorganizar_grade_youtube(
    tarefas_manifesto: list[dict[str, Any]],
    cortes_novos_renderizados: list[dict[str, Any]],
    youtube=None,
    simular: bool = False,
    diferenca_minima_score: float = 12.0,
    agora: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """
    Avalia a fila de agendados futuros no YouTube vs cortes novos renderizados.
    Se um corte novo tiver score_dinamico significativamente superior a um corte já agendado,
    propõe ou executa o reagendamento dos slots.
    """
    agora = agora or datetime.now()
    agendados_futuros = obter_agendados_futuros(tarefas_manifesto, agora=agora)
    
    if not agendados_futuros:
        return []

    # Rankear ambas as listas com o ponderador dinâmico
    ponderador_fila.rankear_tarefas(agendados_futuros, agora=agora)
    ponderador_fila.rankear_tarefas(cortes_novos_renderizados, agora=agora)

    # Identificar cortes novos super-quentes (ex: score >= 85 e temperatura >= 80)
    quentes_novos = [
        t for t in cortes_novos_renderizados
        if t.get("_score_dinamico", 0) >= 85.0 and t.get("_temperatura", 0) >= 75.0
    ]

    if not quentes_novos:
        return []

    remanejamentos = []
    
    # Compara os cortes agendados nos próximos slots (ex: hoje ou amanhã de manhã)
    # Se algum slot próximo estiver ocupado por um corte mais frio, e o corte novo for mais quente:
    for idx_slot, agendado in enumerate(agendados_futuros):
        if not quentes_novos:
            break
        
        melhor_novo = quentes_novos[0]
        score_novo = melhor_novo.get("_score_dinamico", 0)
        score_agendado = agendado.get("_score_dinamico", 0)
        
        # Só troca se a diferença for substancial (anti-churn desnecessário de API)
        if (score_novo - score_agendado) >= diferenca_minima_score:
            dt_slot = agendado["_dt_agendado_brt"]
            
            remanejamentos.append({
                "slot_alvo_brt": dt_slot,
                "corte_antigo": agendado,
                "corte_novo": melhor_novo,
                "delta_score": round(score_novo - score_agendado, 1),
            })
            
            quentes_novos.pop(0)

    if not remanejamentos:
        return []

    print("\n" + "=" * 65)
    print("🔥 REORGANIZAÇÃO DE GRADE SUGERIDA / DETECTADA (CORTES QUENTES)")
    print("=" * 65)
    for r in remanejamentos:
        slot_str = r["slot_alvo_brt"].strftime("%d/%m %H:%M")
        c_novo = r["corte_novo"]
        c_antigo = r["corte_antigo"]
        print(f"⏰ Slot nobre: {slot_str}")
        print(f"   ▶ Puxar: [{c_novo['id']}] Score: {c_novo['_score_dinamico']} (Temp: {c_novo['_temperatura']}) - {c_novo.get('title')[:45]}")
        print(f"   ◀ Postergar: [{c_antigo['id']}] Score: {c_antigo['_score_dinamico']} (Temp: {c_antigo['_temperatura']}) - {c_antigo.get('title')[:45]}")
        print(f"   Δ Diferencial de urgência: +{r['delta_score']} pts")
        print("-" * 65)

    if simular:
        print("🧪 [SIMULAÇÃO] Nenhuma alteração feita na API do YouTube ou no manifesto.")
        return remanejamentos

    if youtube is None:
        youtube = obter_servico_youtube()

    # Executar reagendamento na API e atualizar o manifesto
    # O corte antigo é empurrado para o final da grade disponível
    grade = agendador.obter_grade_horarios(por_dia=6)
    slots_ocupados_todos = agendador.extrair_slots_ocupados(tarefas_manifesto, agora=agora)
    
    updates_manifesto = {}
    
    for r in remanejamentos:
        c_antigo = r["corte_antigo"]
        # Encontra o próximo slot livre no futuro para o corte antigo
        prox_slots = agendador._gerar_proximos_slots_livres(
            grade=grade,
            ocupados=slots_ocupados_todos,
            quantidade=1,
            agora=agora,
            offset_dias=1,
        )
        if prox_slots:
            novo_slot_antigo = prox_slots[0]
            slots_ocupados_todos.append(novo_slot_antigo)
            novo_iso_utc = agendador.brt_para_utc_iso(novo_slot_antigo)
            
            # Atualiza no YouTube
            yt_id = c_antigo["youtube_video_id"]
            print(f"🔄 Reagendando [{c_antigo['id']}] no YouTube para {novo_slot_antigo.strftime('%d/%m %H:%M')}...")
            sucesso = atualizar_horario_youtube(youtube, yt_id, novo_iso_utc)
            if sucesso:
                updates_manifesto[c_antigo["id"]] = {
                    "agendado_para_brt": novo_slot_antigo.strftime("%Y-%m-%d %H:%M"),
                    "agendado_para_utc": novo_iso_utc,
                }
                # Libera o slot original para o corte novo
                c_novo = r["corte_novo"]
                slot_original_brt = r["slot_alvo_brt"]
                slot_original_utc = agendador.brt_para_utc_iso(slot_original_brt)
                c_novo["agendado_para_brt"] = slot_original_brt.strftime("%Y-%m-%d %H:%M")
                c_novo["agendado_para_utc"] = slot_original_utc

    if updates_manifesto:
        manifesto.atualizar_campos(updates_manifesto)
        print(f"✅ Manifesto atualizado com {len(updates_manifesto)} vídeo(s) reagendado(s) com sucesso!")

    return remanejamentos


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspeciona e reorganiza vídeos agendados no YouTube por urgência.")
    parser.add_argument("--simular", action="store_true", help="Simula o reagendamento sem tocar na API do YouTube.")
    args = parser.parse_args()

    dados_manifesto = manifesto.carregar()
    
    # Cortes renderizados elegíveis
    renderizados = [
        t for t in dados_manifesto
        if t.get("status") == "renderizado"
        and t.get("categoria_editorial") != "FORA_DO_NICHO"
    ]
    
    print(f"Cortes renderizados disponíveis: {len(renderizados)}")
    futuros = obter_agendados_futuros(dados_manifesto)
    print(f"Vídeos já agendados no YouTube para o futuro: {len(futuros)}")
    
    reorganizar_grade_youtube(
        tarefas_manifesto=dados_manifesto,
        cortes_novos_renderizados=renderizados,
        simular=args.simular,
    )
