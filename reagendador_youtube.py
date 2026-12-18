"""
Módulo de Reagendamento Inteligente do YouTube via YouTube Data API v3.

Permite inspecionar vídeos agendados no YouTube com data/hora futura e:
  1. Comparar os scores dinâmicos dos vídeos já agendados com cortes novos recém-renderizados.
  2. Identificar oportunidades de troca (swap): se um corte novo tiver urgência/temperatura
     muito superior (ex: breaking news, live do Lula e Janones), puxa o corte quente
     para o próximo slot nobre e empurra o corte frio para o próximo slot livre futuro
     usando `videos.update(status.publishAt)`.
  3. Atualizar o manifesto atômico local e retornar explicitamente os slots libertados e os
     novos horários ocupados pelos vídeos postergados para que o agendador não crie colisões.
  4. Resolver colisões pré-existentes na agenda futura (--corrigir-colisoes).
"""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

import googleapiclient.errors

import agendador
import manifesto
import ponderador_fila
from publicar_youtube import obter_servico_youtube

MAX_REAGENDAMENTOS_POR_VIDEO = 1


def parsear_data_brt(dt_str: Optional[str]) -> Optional[datetime]:
    """Converte string de data no manifesto para datetime."""
    if not dt_str:
        return None
    limpa = str(dt_str).replace(".000Z", "Z")
    try:
        return datetime.strptime(limpa, "%Y-%m-%d %H:%M")
    except ValueError:
        pass
    try:
        dt_utc = datetime.strptime(limpa, "%Y-%m-%dT%H:%M:%SZ")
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


def _proximo_slot_apos(
    dt_minimo: datetime,
    grade: list[str],
    ocupados: list[datetime],
    intervalo_min_minutos: int = agendador.INTERVALO_MINIMO_PADRAO_MIN,
) -> datetime:
    """Encontra o próximo slot livre na `grade` estritamente posterior a `dt_minimo`."""
    dia_cursor = dt_minimo.date()
    for _ in range(365):
        for horario in grade:
            h, m = map(int, horario.split(":"))
            candidato = datetime(dia_cursor.year, dia_cursor.month, dia_cursor.day, h, m, 0)
            if candidato <= dt_minimo:
                continue
            if not agendador._tem_conflito(candidato, ocupados, intervalo_min_minutos):
                return candidato
        dia_cursor += timedelta(days=1)
    raise RuntimeError(f"Não foi possível encontrar slot livre após {dt_minimo}.")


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
    por_dia: int = 6,
    slots_custom: Optional[str] = None,
    intervalo_min_minutos: int = agendador.INTERVALO_MINIMO_PADRAO_MIN,
    max_reagendamentos: int = MAX_REAGENDAMENTOS_POR_VIDEO,
    validador_novo: Optional[Callable[[dict[str, Any]], tuple[bool, Optional[str]]]] = None,
) -> list[dict[str, Any]]:
    """
    Avalia a fila de agendados futuros no YouTube vs cortes novos renderizados.
    Se um corte novo tiver score_dinamico significativamente superior a um corte já agendado,
    propõe ou executa o reagendamento dos slots sem gerar colisões.
    Nunca reagenda antes de validar os cortes novos (quando validador_novo é informado) e
    bloqueia qualquer vídeo que já tenha atingido max_reagendamentos.
    """
    agora = agora or datetime.now()
    cortes_novos_validos = list(cortes_novos_renderizados)
    if validador_novo is not None:
        cortes_novos_validos = []
        for c_novo in cortes_novos_renderizados:
            ok, motivo = validador_novo(c_novo)
            if ok:
                cortes_novos_validos.append(c_novo)
            else:
                print(
                    f"⏭️  Corte novo [{c_novo.get('id')}] reprovado na pré-validação "
                    f"({motivo}); nenhum vídeo existente será reagendado por ele."
                )
        if not cortes_novos_validos:
            return []

    agendados_futuros = obter_agendados_futuros(tarefas_manifesto, agora=agora)

    if not agendados_futuros:
        return []

    contagem_slots = Counter(t["_dt_agendado_brt"] for t in agendados_futuros)

    # Anota _score_dinamico e _temperatura mantendo agendados_futuros em ordem cronológica
    ponderador_fila.rankear_tarefas(agendados_futuros, agora=agora)
    novos_ranqueados = ponderador_fila.rankear_tarefas(cortes_novos_validos, agora=agora)

    # Identifica cortes novos super-quentes (score >= 85 e temperatura >= 75)
    quentes_novos = [
        t for t in novos_ranqueados
        if t.get("_score_dinamico", 0) >= 85.0 and t.get("_temperatura", 0) >= 75.0
    ]

    if not quentes_novos:
        return []

    remanejamentos: list[dict[str, Any]] = []
    for agendado in agendados_futuros:
        if not quentes_novos:
            break

        qtd_reag = int(agendado.get("reagendamentos_count") or 0)
        if qtd_reag >= max_reagendamentos:
            print(
                f"🔒 Vídeo [{agendado.get('id')}] já foi reagendado {qtd_reag}x "
                f"(limite {max_reagendamentos}); bloqueando novo reagendamento."
            )
            continue

        dt_slot = agendado["_dt_agendado_brt"]
        if contagem_slots[dt_slot] > 1:
            print(
                f"⚠️  Slot {dt_slot.strftime('%d/%m %H:%M')} já possui {contagem_slots[dt_slot]} vídeos; "
                "pulando swap automático (use reagendador_youtube.py --corrigir-colisoes)."
            )
            continue

        melhor_novo = quentes_novos[0]
        score_novo = melhor_novo.get("_score_dinamico", 0)
        score_agendado = agendado.get("_score_dinamico", 0)

        if (score_novo - score_agendado) >= diferenca_minima_score:
            remanejamentos.append({
                "slot_alvo_brt": dt_slot,
                "slot_alvo_utc": agendador.brt_para_utc_iso(dt_slot),
                "corte_antigo": agendado,
                "corte_novo": melhor_novo,
                "delta_score": round(score_novo - score_agendado, 1),
                "novo_slot_antigo_brt": None,
                "novo_slot_antigo_utc": None,
                "executado": False,
                "simulado": bool(simular),
            })
            quentes_novos.pop(0)

    if not remanejamentos:
        return []

    grade = agendador.obter_grade_horarios(por_dia=por_dia, slots_custom=slots_custom)
    slots_ocupados_todos = agendador.extrair_slots_ocupados(tarefas_manifesto, agora=agora)
    limite_agora = agora + timedelta(minutes=agendador.FOLGA_MINIMA_AGORA_MIN)

    # Pré-calcula os novos slots dos vídeos postergados em ordem sem colisão
    for r in remanejamentos:
        dt_minimo = max(limite_agora, r["slot_alvo_brt"])
        novo_slot_antigo = _proximo_slot_apos(
            dt_minimo=dt_minimo,
            grade=grade,
            ocupados=slots_ocupados_todos,
            intervalo_min_minutos=intervalo_min_minutos,
        )
        slots_ocupados_todos.append(novo_slot_antigo)
        r["novo_slot_antigo_brt"] = novo_slot_antigo
        r["novo_slot_antigo_utc"] = agendador.brt_para_utc_iso(novo_slot_antigo)

    print("\n" + "=" * 65)
    print("🔥 REORGANIZAÇÃO DE GRADE SUGERIDA / DETECTADA (CORTES QUENTES)")
    print("=" * 65)
    for r in remanejamentos:
        slot_str = r["slot_alvo_brt"].strftime("%d/%m %H:%M")
        novo_ant_str = r["novo_slot_antigo_brt"].strftime("%d/%m %H:%M")
        c_novo = r["corte_novo"]
        c_antigo = r["corte_antigo"]
        print(f"⏰ Slot nobre: {slot_str}")
        print(f"   ▶ Puxar: [{c_novo['id']}] Score: {c_novo['_score_dinamico']} (Temp: {c_novo['_temperatura']}) - {c_novo.get('title', '')[:45]}")
        print(f"   ◀ Postergar: [{c_antigo['id']}] Score: {c_antigo['_score_dinamico']} -> {novo_ant_str} - {c_antigo.get('title', '')[:45]}")
        print(f"   Δ Diferencial de urgência: +{r['delta_score']} pts")
        print("-" * 65)

    if simular:
        print("🧪 [SIMULAÇÃO] Nenhuma alteração feita na API do YouTube ou no manifesto.")
        return remanejamentos

    if youtube is None:
        youtube = obter_servico_youtube()

    updates_manifesto: dict[str, dict[str, Any]] = {}
    for r in remanejamentos:
        c_antigo = r["corte_antigo"]
        novo_slot_antigo = r["novo_slot_antigo_brt"]
        novo_iso_utc = r["novo_slot_antigo_utc"]
        yt_id = c_antigo["youtube_video_id"]

        print(f"🔄 Reagendando [{c_antigo['id']}] no YouTube para {novo_slot_antigo.strftime('%d/%m %H:%M')}...")
        sucesso = atualizar_horario_youtube(youtube, yt_id, novo_iso_utc)
        if sucesso:
            novo_brt_str = novo_slot_antigo.strftime("%Y-%m-%d %H:%M")
            novo_count = int(c_antigo.get("reagendamentos_count") or 0) + 1
            c_antigo["agendado_para_brt"] = novo_brt_str
            c_antigo["agendado_para_utc"] = novo_iso_utc
            c_antigo["reagendamentos_count"] = novo_count
            c_antigo["_dt_agendado_brt"] = novo_slot_antigo
            updates_manifesto[c_antigo["id"]] = {
                "agendado_para_brt": novo_brt_str,
                "agendado_para_utc": novo_iso_utc,
                "reagendamentos_count": novo_count,
            }
            r["executado"] = True

    if updates_manifesto:
        manifesto.atualizar_campos(updates_manifesto)
        print(f"✅ Manifesto atualizado com {len(updates_manifesto)} vídeo(s) reagendado(s) com sucesso!")

    return remanejamentos


def resolver_colisoes_agenda(
    tarefas_manifesto: list[dict[str, Any]],
    youtube=None,
    por_dia: int = 6,
    slots_custom: Optional[str] = None,
    intervalo_min_minutos: int = agendador.INTERVALO_MINIMO_PADRAO_MIN,
    simular: bool = False,
    agora: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """
    Detecta vídeos agendados no futuro que compartilham o mesmo horário (ou distância
    inferior a `intervalo_min_minutos`), mantém o corte de maior score no slot original
    e move os excedentes para os próximos slots livres da grade.
    """
    agora = agora or datetime.now()
    futuros = obter_agendados_futuros(tarefas_manifesto, agora=agora)
    if not futuros:
        return []

    ponderador_fila.rankear_tarefas(futuros, agora=agora)

    por_slot: dict[datetime, list[dict[str, Any]]] = defaultdict(list)
    for t in futuros:
        por_slot[t["_dt_agendado_brt"]].append(t)

    mantidos: list[dict[str, Any]] = []
    excedentes: list[dict[str, Any]] = []

    for dt_slot in sorted(por_slot.keys()):
        grupo = sorted(
            por_slot[dt_slot],
            key=lambda x: (-float(x.get("_score_dinamico", 0)), str(x.get("criado_em") or ""), str(x.get("id") or "")),
        )
        candidato_principal = grupo[0]
        if any(
            abs((dt_slot - m["_dt_agendado_brt"]).total_seconds()) / 60.0 < intervalo_min_minutos
            for m in mantidos
        ):
            excedentes.extend(grupo)
        else:
            mantidos.append(candidato_principal)
            excedentes.extend(grupo[1:])

    if not excedentes:
        print("✅ Nenhuma colisão detectada nos vídeos futuros agendados.")
        return []

    grade = agendador.obter_grade_horarios(por_dia=por_dia, slots_custom=slots_custom)
    # Slots já ocupados: futuros mantidos + recentes dentro da janela passada
    slots_ocupados: list[datetime] = [
        dt for dt in agendador.extrair_slots_ocupados(tarefas_manifesto, agora=agora) if dt <= agora
    ] + [m["_dt_agendado_brt"] for m in mantidos]
    slots_ocupados.sort()

    excedentes.sort(
        key=lambda x: (-float(x.get("_score_dinamico", 0)), x["_dt_agendado_brt"], str(x.get("id") or ""))
    )

    limite_agora = agora + timedelta(minutes=agendador.FOLGA_MINIMA_AGORA_MIN)
    plano_correcao: list[dict[str, Any]] = []

    for t in excedentes:
        dt_orig = t["_dt_agendado_brt"]
        novo_slot = _proximo_slot_apos(
            dt_minimo=max(limite_agora, dt_orig),
            grade=grade,
            ocupados=slots_ocupados,
            intervalo_min_minutos=intervalo_min_minutos,
        )
        slots_ocupados.append(novo_slot)
        plano_correcao.append({
            "tarefa": t,
            "slot_anterior_brt": dt_orig,
            "novo_slot_brt": novo_slot,
            "novo_slot_utc": agendador.brt_para_utc_iso(novo_slot),
            "executado": False,
        })

    print("\n" + "=" * 65)
    print(f"🛠️  CORREÇÃO DE COLISÕES NA AGENDA ({len(plano_correcao)} vídeo(s))")
    print("=" * 65)
    for item in plano_correcao:
        t = item["tarefa"]
        de_str = item["slot_anterior_brt"].strftime("%d/%m %H:%M")
        para_str = item["novo_slot_brt"].strftime("%d/%m %H:%M")
        print(f"  • [{t['id']}] ({t.get('youtube_video_id')}) {de_str} -> {para_str} | {t.get('title', '')[:45]}")

    if simular:
        print("🧪 [SIMULAÇÃO] Nenhuma alteração feita na API do YouTube ou no manifesto.")
        return plano_correcao

    if youtube is None:
        youtube = obter_servico_youtube()

    updates_manifesto: dict[str, dict[str, Any]] = {}
    for item in plano_correcao:
        t = item["tarefa"]
        novo_slot = item["novo_slot_brt"]
        novo_utc = item["novo_slot_utc"]
        if atualizar_horario_youtube(youtube, t["youtube_video_id"], novo_utc):
            novo_brt_str = novo_slot.strftime("%Y-%m-%d %H:%M")
            novo_count = int(t.get("reagendamentos_count") or 0) + 1
            t["agendado_para_brt"] = novo_brt_str
            t["agendado_para_utc"] = novo_utc
            t["reagendamentos_count"] = novo_count
            t["_dt_agendado_brt"] = novo_slot
            updates_manifesto[t["id"]] = {
                "agendado_para_brt": novo_brt_str,
                "agendado_para_utc": novo_utc,
                "reagendamentos_count": novo_count,
            }
            item["executado"] = True

    if updates_manifesto:
        manifesto.atualizar_campos(updates_manifesto)
        print(f"✅ {len(updates_manifesto)} colisão(ões) resolvida(s) no YouTube e salvas no manifesto!")

    return plano_correcao


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspeciona e reorganiza vídeos agendados no YouTube por urgência.")
    parser.add_argument("--simular", action="store_true", help="Simula o reagendamento sem tocar na API do YouTube.")
    parser.add_argument("--corrigir-colisoes", action="store_true", help="Desfaz colisões existentes nos vídeos agendados futuros.")
    parser.add_argument("--por-dia", type=int, default=6, help="Grade diária (padrão: 6).")
    args = parser.parse_args()

    dados_manifesto = manifesto.carregar()

    if args.corrigir_colisoes:
        resolver_colisoes_agenda(
            tarefas_manifesto=dados_manifesto,
            por_dia=args.por_dia,
            simular=args.simular,
        )
    else:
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
            por_dia=args.por_dia,
        )
