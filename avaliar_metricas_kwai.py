"""
Módulo de Avaliação de Desempenho e Inteligência do Kwai via Android ADB.

Conecta ao celular USB ou emulador (BlueStacks) via publicar_kwai.conectar_dispositivo(),
navega pela grade de publicações do perfil no app Kwai (com.kwai.video), coleta
visualizações, curtidas, comentários e compartilhamentos de cada corte publicado,
salva os dados no manifesto (temp/tarefas_corte.json), gera o relatório executivo
(cortes_prontos/relatorio_desempenho_kwai.md) e exporta padrões vencedores
(prompts/padroes_vencedores_kwai.json) para retroalimentar a curadoria IA.
"""

import argparse
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import manifesto
import publicar_kwai

# =====================================================================
# 1. CONFIGURAÇÕES E CAMINHOS
# =====================================================================

BASE_DIR = Path(__file__).resolve().parent
PROMPTS_DIR = BASE_DIR / "prompts"
CORTES_PRONTOS_DIR = BASE_DIR / "cortes_prontos"
RELATORIO_KWAI_MD = CORTES_PRONTOS_DIR / "relatorio_desempenho_kwai.md"
PADROES_KWAI_JSON = PROMPTS_DIR / "padroes_vencedores_kwai.json"

LOGS_DIR = BASE_DIR / "logs"
KWAI_PACKAGE = "com.kwai.video"
KWAI_PERFIL_IDENTIFICADORES_PADRAO: tuple[str, ...] = ("rdsdogsLover", "Mathilda News")
_PLAYER_METRIC_RESOURCE_IDS: set[str] = {
    "com.kwai.video.basis:id/bottom_browse_record_text",
    "com.kwai.video.basis:id/like_count_view",
    "com.kwai.video.basis:id/comment_count_view",
    "com.kwai.video.basis:id/slide_play_tv_user_info_desc",
}
MAX_REPETICOES_CONSECUTIVAS_METRICAS: int = 3
JANELA_VIDEO_RECEM_PUBLICADO_MINUTOS: float = 5.0
LIMITE_VIEWS_RECEM_PUBLICADO: int = 10_000


# =====================================================================
# 2. PARSERS DE NÚMEROS E XML DO KWAI
# =====================================================================

def parsear_numero_kwai(texto: str) -> int:
    """
    Converte textos do Kwai PT-BR para inteiro:
    - '284 Visualizações' -> 284
    - '1,5 mil Visualizações' -> 1500
    - '176,1 mil' -> 176100
    - '1,2 mi' / '1.2M' -> 1200000
    - 'Comentar' / 'Compartilhar' / '' -> 0
    """
    if not texto:
        return 0
    t = texto.strip().lower()
    t = t.replace("visualizações", "").replace("visualização", "").strip()
    if not t or any(p in t for p in ["comentar", "compartilhar", "curtir", "seja o primeiro"]):
        return 0

    multiplicador = 1
    if "mi" in t and "mil" not in t:
        multiplicador = 1_000_000
        t = t.replace("mi", "").strip()
    elif "m" in t and "mil" not in t:
        multiplicador = 1_000_000
        t = t.replace("m", "").strip()
    elif "mil" in t:
        multiplicador = 1_000
        t = t.replace("mil", "").strip()
    elif "k" in t:
        multiplicador = 1_000
        t = t.replace("k", "").strip()

    # Normaliza separadores decimais (ex: '176,1' -> '176.1')
    m = re.search(r"[\d.,]+", t)
    if not m:
        return 0
    num_str = m.group(0)
    if multiplicador > 1:
        num_str = num_str.replace(",", ".")
    else:
        num_str = num_str.replace(".", "").replace(",", "")

    try:
        return int(round(float(num_str) * multiplicador))
    except ValueError:
        return 0


def parsear_bounds(bounds_str: str) -> tuple[int, int, int, int]:
    """Converte '[x1,y1][x2,y2]' em (x1, y1, x2, y2)."""
    nums = list(map(int, re.findall(r"\d+", bounds_str)))
    if len(nums) == 4:
        return nums[0], nums[1], nums[2], nums[3]
    return 0, 0, 0, 0


def extrair_metricas_tela_player(xml: str) -> dict[str, Any]:
    """Extrai views, likes, comments, shares e legenda da hierarquia XML do player Kwai."""
    vazias = {"views": 0, "likes": 0, "comments": 0, "shares": 0, "legenda": ""}
    if not xml or not xml.strip():
        return vazias
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return vazias
    views = 0
    likes = 0
    comments = 0
    shares = 0
    legenda = ""

    for node in root.iter("node"):
        if not _node_visivel_na_tela(node):
            continue
        rid = (node.attrib.get("resource-id") or "").strip()
        txt = (node.attrib.get("text") or "").strip()

        if rid == "com.kwai.video.basis:id/bottom_browse_record_text":
            views = parsear_numero_kwai(txt)
        elif rid == "com.kwai.video.basis:id/like_count_view":
            likes = parsear_numero_kwai(txt)
        elif rid == "com.kwai.video.basis:id/comment_count_view":
            comments = parsear_numero_kwai(txt)
        elif rid == "com.kwai.video.basis:id/forward_count":
            shares = parsear_numero_kwai(txt)
        elif rid == "com.kwai.video.basis:id/slide_play_tv_user_info_desc" and txt:
            legenda = txt

    return {
        "views": views,
        "likes": likes,
        "comments": comments,
        "shares": shares,
        "legenda": legenda,
    }


def _swipe_adb(device, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 320) -> None:
    """Executa swipe via 'adb shell input swipe' (mais confiável que u2.swipe no BlueStacks)."""
    device.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(duration_ms)}")


def acordar_tela_adb(device) -> None:
    """Acorda o ecrã do dispositivo/emulador e dispensa eventual lockscreen antes da navegação."""
    try:
        device.screen_on()
    except Exception:
        pass
    try:
        device.shell("input keyevent KEYCODE_WAKEUP")
        device.shell("wm dismiss-keyguard")
    except Exception:
        pass
    time.sleep(0.8)

    try:
        if not device.info.get("screenOn", True):
            device.screen_on()
            device.shell("input keyevent KEYCODE_WAKEUP")
            device.shell("wm dismiss-keyguard")
            time.sleep(0.8)
    except Exception:
        pass


def _dispensar_overlays_kwai(device) -> None:
    """Sai de telas React Native/popups e fecha modais de splash, promoção ou pós-upload."""
    for _ in range(5):
        try:
            atual = device.app_current()
        except Exception:
            break
        if "KwaiRnActivity" in (atual.get("activity") or ""):
            device.press("back")
            time.sleep(1.0)
        else:
            break

    for _ in range(3):
        fechou = False
        for skip_txt in ("Pular", "Skip", "Fechar", "Agora não", "Depois", "Entendi", "OK", "Dispensar", "Cancelar"):
            try:
                el = device(textContains=skip_txt)
                if el.exists:
                    el.click()
                    time.sleep(1.0)
                    fechou = True
                    break
            except Exception:
                continue
        if fechou:
            continue
        for desc_txt in ("Fechar", "Close", "Dispensar"):
            try:
                el = device(descriptionContains=desc_txt)
                if el.exists:
                    el.click()
                    time.sleep(1.0)
                    fechou = True
                    break
            except Exception:
                continue
        if not fechou:
            break


def _clicar_aba_perfil(device, timeout: float = 10.0) -> bool:
    """Localiza e clica na aba 'Perfil' usando estritamente seletores de UI (sem coordenadas fixas)."""
    try:
        _, h = device.window_size()
    except Exception:
        h = 1280
    limite_barra_inferior = int(h * 0.75)

    fim = time.time() + timeout
    while time.time() < fim:
        for seletor in (
            device(resourceId="com.kwai.video.basis:id/id_home_bottom_tab_me"),
            device(resourceId="com.kwai.video.basis:id/consume_tab_text", text="Perfil"),
        ):
            try:
                if seletor.exists:
                    seletor.click()
                    time.sleep(2.0)
                    return True
            except Exception:
                continue

        # Fallback por texto/descrição restrito à barra inferior de navegação
        for criterios in (
            {"text": "Perfil"},
            {"text": "Eu"},
            {"text": "Me"},
            {"descriptionContains": "Perfil"},
        ):
            try:
                for match in device(**criterios):
                    bounds = match.info.get("bounds") or {}
                    top = bounds.get("top", 0)
                    bottom = bounds.get("bottom", 0)
                    left = bounds.get("left", 0)
                    right = bounds.get("right", 0)
                    if top >= limite_barra_inferior and right > left and bottom > top:
                        device.click((left + right) // 2, (top + bottom) // 2)
                        time.sleep(2.0)
                        return True
            except Exception:
                continue

        time.sleep(0.5)

    return False


def obter_identificadores_perfil(perfil_override: Optional[str] = None) -> tuple[str, ...]:
    """Retorna os identificadores esperados (@ / nome) do perfil alvo no Kwai."""
    bruto = perfil_override if perfil_override is not None else os.getenv("KWAI_PERFIL_IDENTIFICADORES", "")
    if bruto and bruto.strip():
        itens: list[str] = []
        vistos: set[str] = set()
        for parte in bruto.split(","):
            limpo = parte.strip().lstrip("@")
            if limpo and limpo.lower() not in vistos:
                vistos.add(limpo.lower())
                itens.append(limpo)
        if itens:
            return tuple(itens)
    return KWAI_PERFIL_IDENTIFICADORES_PADRAO


def _node_visivel_na_tela(node: ET.Element) -> bool:
    """Retorna False se o nó estiver marcado como invisível ou com bounds nulos/inválidos."""
    if (node.attrib.get("visible-to-user") or "").strip().lower() == "false":
        return False
    bounds = (node.attrib.get("bounds") or "").strip()
    if bounds:
        x1, y1, x2, y2 = parsear_bounds(bounds)
        if x2 <= x1 or y2 <= y1 or x2 <= 0 or y2 <= 0:
            return False
    return True


def _xml_esta_no_player(xml: str) -> bool:
    """Retorna True se a hierarquia XML exibir controles/métricas visíveis do player ou feed."""
    if not xml or not xml.strip():
        return False
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return False
    for node in root.iter("node"):
        rid = (node.attrib.get("resource-id") or "").strip()
        if rid in _PLAYER_METRIC_RESOURCE_IDS and _node_visivel_na_tela(node):
            return True
    return False


def xml_confirma_perfil_alvo(
    xml: str,
    identificadores: Optional[tuple[str, ...] | list[str]] = None,
) -> bool:
    """
    Confirma pela hierarquia XML que estamos na aba Perfil da conta configurada
    (ex.: @rdsdogsLover / Mathilda News) e não no feed Home ou player de terceiros.
    """
    if not xml or not xml.strip():
        return False
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return False

    ids_brutos = obter_identificadores_perfil() if identificadores is None else identificadores
    alvos = [
        re.sub(r"\s+", " ", str(i).strip()).lstrip("@").lower()
        for i in ids_brutos
        if str(i).strip().lstrip("@")
    ]
    if not alvos:
        return False

    encontrou_identificador = False
    for node in root.iter("node"):
        if not _node_visivel_na_tela(node):
            continue
        rid = (node.attrib.get("resource-id") or "").strip()
        if rid in _PLAYER_METRIC_RESOURCE_IDS:
            return False
        if encontrou_identificador:
            continue
        for bruto in (node.attrib.get("text") or "", node.attrib.get("content-desc") or ""):
            texto_norm = re.sub(r"\s+", " ", bruto.strip()).lower().replace("@", "")
            if not texto_norm:
                continue
            if any(re.search(rf"(?<!\w){re.escape(alvo)}(?!\w)", texto_norm) for alvo in alvos):
                encontrou_identificador = True
                break

    return encontrou_identificador


def _parse_iso_dt(valor: Any) -> Optional[datetime]:
    if not valor:
        return None
    try:
        return datetime.fromisoformat(str(valor).strip())
    except (TypeError, ValueError):
        return None


def validar_sanidade_metricas_kwai(
    coletados: list[dict[str, Any]],
    agora: Optional[datetime] = None,
    max_repeticoes_consecutivas: int = MAX_REPETICOES_CONSECUTIVAS_METRICAS,
    janela_recem_publicado_min: float = JANELA_VIDEO_RECEM_PUBLICADO_MINUTOS,
    max_views_recem_publicado: int = LIMITE_VIEWS_RECEM_PUBLICADO,
) -> tuple[bool, Optional[str]]:
    """
    Valida sanidade dos dados coletados no Kwai antes de atualizar manifesto e JSON:
    1) Bloqueia se >= 3 vídeos consecutivos retornarem exatamente (views, likes, comments).
    2) Bloqueia se um vídeo publicado há < 5 minutos aparecer com >= 10.000 views.
    """
    if not coletados:
        return False, "Nenhum registro coletado para validar."

    tupla_anterior: Optional[tuple[int, int, int]] = None
    consecutivos = 0
    for r in coletados:
        views = int(r.get("views", 0) or 0)
        likes = int(r.get("likes", 0) or 0)
        comments = int(r.get("comments", 0) or 0)
        tupla = (views, likes, comments)

        if tupla == tupla_anterior:
            consecutivos += 1
        else:
            tupla_anterior = tupla
            consecutivos = 1

        if consecutivos >= max_repeticoes_consecutivas:
            return (
                False,
                f"{consecutivos} vídeos consecutivos retornaram exatamente a mesma tupla "
                f"(views={views}, likes={likes}, comments={comments}).",
            )

        pub_dt = _parse_iso_dt(r.get("kwai_publicado_em"))
        if pub_dt is not None:
            ref_dt = agora or _parse_iso_dt(r.get("atualizado_em")) or datetime.now()
            if pub_dt.tzinfo is not None and ref_dt.tzinfo is None:
                pub_cmp = pub_dt.astimezone().replace(tzinfo=None)
                ref_cmp = ref_dt
            elif pub_dt.tzinfo is None and ref_dt.tzinfo is not None:
                pub_cmp = pub_dt
                ref_cmp = ref_dt.astimezone().replace(tzinfo=None)
            else:
                pub_cmp = pub_dt
                ref_cmp = ref_dt
            idade_seg = (ref_cmp - pub_cmp).total_seconds()
            if -60.0 <= idade_seg < janela_recem_publicado_min * 60.0 and views >= max_views_recem_publicado:
                return (
                    False,
                    f"Vídeo [{r.get('id', '?')}] publicado há {max(0, int(round(idade_seg)))}s "
                    f"(< {janela_recem_publicado_min:g} min) apareceu com {views} views.",
                )

    return True, None


def _salvar_diagnostico_kwai(device, motivo: str) -> None:
    """Salva dump XML da hierarquia de UI e screenshot em logs/ para diagnóstico de falhas."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        xml_path = LOGS_DIR / f"kwai_diag_{ts}.xml"
        png_path = LOGS_DIR / f"kwai_diag_{ts}.png"
        try:
            xml = device.dump_hierarchy()
            if xml:
                xml_path.write_text(xml, encoding="utf-8")
                print(f"🩺 Dump XML de diagnóstico ({motivo}) salvo em: {xml_path}")
        except Exception:
            pass
        try:
            if hasattr(device, "screenshot"):
                device.screenshot(str(png_path))
                print(f"📸 Screenshot de diagnóstico salvo em: {png_path}")
        except Exception:
            pass
    except Exception:
        pass


def _aguardar_grade_perfil(
    device,
    timeout: float = 8.0,
    identificadores: Optional[tuple[str, ...] | list[str]] = None,
) -> bool:
    """Aguarda a UI confirmar explicitamente o @/nome do perfil alvo (fora do player/feed)."""
    fim = time.time() + timeout
    while time.time() < fim:
        try:
            xml = device.dump_hierarchy()
            if xml_confirma_perfil_alvo(xml, identificadores=identificadores):
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def _aguardar_app_primeiro_plano(device, timeout: float = 12.0) -> bool:
    """Aguarda o pacote com.kwai.video assumir o primeiro plano após app_start."""
    fim = time.time() + timeout
    while time.time() < fim:
        try:
            atual = device.app_current()
            if atual.get("package") == KWAI_PACKAGE:
                return True
        except Exception:
            pass
        time.sleep(0.6)
    return False


def abrir_perfil_kwai(
    device,
    max_tentativas: int = 3,
    identificadores: Optional[tuple[str, ...] | list[str]] = None,
) -> bool:
    """
    Acorda a tela via ADB, força o retorno limpo ao ecrã inicial do Kwai e
    navega deterministicamente para a aba 'Perfil' confirmando o @/nome alvo.
    """
    acordar_tela_adb(device)
    alvos = tuple(identificadores) if identificadores is not None else obter_identificadores_perfil()

    for tentativa in range(1, max_tentativas + 1):
        print(f"🚀 Reiniciando Kwai para estado inicial determinístico (tentativa {tentativa}/{max_tentativas})...")
        try:
            device.app_stop(KWAI_PACKAGE)
        except Exception:
            pass
        try:
            device.shell(f"am force-stop {KWAI_PACKAGE}")
        except Exception:
            pass
        time.sleep(2.0)

        device.app_start(KWAI_PACKAGE)
        _aguardar_app_primeiro_plano(device, timeout=12.0)
        time.sleep(4.0)

        _dispensar_overlays_kwai(device)

        if _clicar_aba_perfil(device, timeout=10.0):
            _dispensar_overlays_kwai(device)
            if _aguardar_grade_perfil(device, timeout=5.0, identificadores=alvos):
                return True
            # Retry rápido sem reiniciar caso splash/banner tenha engolido o 1º clique
            _dispensar_overlays_kwai(device)
            if _clicar_aba_perfil(device, timeout=4.0):
                _dispensar_overlays_kwai(device)
                if _aguardar_grade_perfil(device, timeout=5.0, identificadores=alvos):
                    return True

        try:
            atual = device.app_current()
            print(
                f"⚠️ Navegação para 'Perfil' ({', '.join(alvos)}) não confirmada na tentativa "
                f"{tentativa} (tela atual: {atual})."
            )
        except Exception:
            print(f"⚠️ Navegação para 'Perfil' ({', '.join(alvos)}) não confirmada na tentativa {tentativa}.")

    return False


def _buscar_coord_primeiro_video_no_xml(xml: str, altura_tela: int) -> Optional[tuple[int, int]]:
    """Extrai o centro (x, y) do primeiro thumb não-fixado dentro da faixa segura da tela."""
    if not xml or not xml.strip():
        return None
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    fixados_bounds: list[tuple[int, int, int, int]] = []
    thumbs_bounds: list[tuple[int, int, int, int]] = []
    limite_inferior_y = int(altura_tela * 0.80)

    for node in root.iter("node"):
        if not _node_visivel_na_tela(node):
            continue
        rid = (node.attrib.get("resource-id") or "").strip()
        txt = (node.attrib.get("text") or "").strip()
        bounds = parsear_bounds(node.attrib.get("bounds", ""))
        if rid == "com.kwai.video.basis:id/id_home_bottom_tab_me" and bounds[1] > 0:
            limite_inferior_y = min(limite_inferior_y, bounds[1] - 12)
        elif rid == "com.kwai.video.basis_extension:id/top_label" or "fixado" in txt.lower():
            if bounds != (0, 0, 0, 0):
                fixados_bounds.append(bounds)
        elif rid == "com.kwai.video.basis_extension:id/thumb":
            larg = bounds[2] - bounds[0]
            alt = bounds[3] - bounds[1]
            if larg >= 100 and alt >= int(larg * 0.9):
                thumbs_bounds.append(bounds)

    thumbs_bounds.sort(key=lambda b: (b[1] // 50, b[0]))
    limite_superior_y = int(altura_tela * 0.22)

    for tb in thumbs_bounds:
        x1, y1, x2, y2 = tb
        eh_fixado = False
        for fb in fixados_bounds:
            fx1, fy1, fx2, fy2 = fb
            if fx1 >= x1 - 10 and fx2 <= x2 + 10 and fy1 >= y1 - 10 and fy2 <= y2 + 10:
                eh_fixado = True
                break
        if not eh_fixado:
            cx = (x1 + x2) // 2
            cy = (y1 + y2) // 2
            if limite_superior_y <= cy <= limite_inferior_y:
                return cx, cy

    return None


def localizar_primeiro_video_nao_fixado(
    device,
    identificadores: Optional[tuple[str, ...] | list[str]] = None,
    max_ciclos: int = 3,
) -> Optional[tuple[int, int]]:
    """
    Analisa a grade do perfil do Kwai e encontra o centro (x, y) do primeiro
    vídeo NÃO fixado no topo (ou seja, o corte mais recente postado).
    """
    alvos = tuple(identificadores) if identificadores is not None else obter_identificadores_perfil()

    for ciclo in range(1, max_ciclos + 1):
        if not abrir_perfil_kwai(device, identificadores=alvos):
            _salvar_diagnostico_kwai(device, f"falha_abrir_perfil_ciclo_{ciclo}")
            continue

        w, h = device.window_size()
        _dispensar_overlays_kwai(device)

        # Aguarda brevemente a grade de thumbs carregar antes de rolar
        for _ in range(4):
            xml_wait = device.dump_hierarchy()
            if _buscar_coord_primeiro_video_no_xml(xml_wait, h):
                break
            time.sleep(1.0)

        # Inspeciona o XML atual ANTES de rolar; na primeira leitura exige confirmação explícita do @/nome alvo
        for tentativa in range(5):
            xml = device.dump_hierarchy()
            if tentativa == 0:
                if not xml_confirma_perfil_alvo(xml, identificadores=alvos):
                    print(
                        f"❌ Hierarquia de UI não confirmou o perfil alvo ({', '.join(alvos)}) antes do clique na grade."
                    )
                    _salvar_diagnostico_kwai(device, f"perfil_nao_confirmado_ciclo_{ciclo}")
                    break
            elif _xml_esta_no_player(xml):
                print("❌ UI inesperadamente no player/feed durante rolagem da grade; abortando ciclo.")
                _salvar_diagnostico_kwai(device, f"player_inesperado_ciclo_{ciclo}")
                break

            coord = _buscar_coord_primeiro_video_no_xml(xml, h)
            if coord:
                return coord

            if tentativa < 4:
                _swipe_adb(device, int(w * 0.5), int(h * 0.62), int(w * 0.5), int(h * 0.25), duration_ms=350)
                time.sleep(1.2)

        _salvar_diagnostico_kwai(device, f"grade_nao_localizada_ciclo_{ciclo}")
        if ciclo < max_ciclos:
            print(f"🔄 Grade de vídeos não localizada (ciclo {ciclo}/{max_ciclos}). Reiniciando fluxo...")

    return None


def _player_aberto(device) -> bool:
    """Verifica se a UI atual corresponde ao player de vídeo do Kwai."""
    for rid in (
        "com.kwai.video.basis:id/bottom_browse_record_text",
        "com.kwai.video.basis:id/like_count_view",
        "com.kwai.video.basis:id/comment_count_view",
        "com.kwai.video.basis:id/slide_play_tv_user_info_desc",
    ):
        try:
            if device(resourceId=rid).exists:
                return True
        except Exception:
            continue
    return False


# =====================================================================
# 3. COLETA SEQUENCIAL NO APP KWAI
# =====================================================================

def coletar_metricas_kwai(
    device,
    tarefas_kwai: list[dict[str, Any]],
    limite: Optional[int] = None,
    identificadores: Optional[tuple[str, ...] | list[str]] = None,
) -> list[dict[str, Any]]:
    """
    Abre o corte mais recente não-fixado no perfil do Kwai e desliza para cima
    coletando views, curtidas, comentários e compartilhamentos de cada corte.
    """
    alvo_lista = tarefas_kwai[:limite] if (limite and limite > 0) else tarefas_kwai
    total = len(alvo_lista)

    if total == 0:
        print("⚠️ Nenhum corte marcado como publicado no Kwai encontrado no manifesto.")
        return []

    print(f"🔎 Localizando o corte mais recente no perfil do Kwai ({total} vídeos para auditar)...")
    coord = localizar_primeiro_video_nao_fixado(device, identificadores=identificadores)
    if not coord:
        print("❌ Não foi possível localizar a grade de vídeos no perfil do Kwai.")
        print("-> Abra o app Kwai na aba 'Perfil' e tente novamente.")
        return []

    cx, cy = coord
    print(f"🎬 Abrindo o vídeo mais recente na grade ({cx}, {cy})...")
    device.click(cx, cy)
    time.sleep(2.5)

    # Verifica se entrou efetivamente no player; caso contrário re-localiza dinamicamente
    if not _player_aberto(device):
        print("⚠️ Player ainda não abriu, dispensando eventuais overlays e re-localizando thumb...")
        _dispensar_overlays_kwai(device)
        w_tmp, h_tmp = device.window_size()
        _swipe_adb(device, int(w_tmp * 0.5), int(h_tmp * 0.62), int(w_tmp * 0.5), int(h_tmp * 0.35), duration_ms=300)
        time.sleep(1.2)
        xml_retry = device.dump_hierarchy()
        coord_retry = (
            None
            if _xml_esta_no_player(xml_retry)
            else _buscar_coord_primeiro_video_no_xml(xml_retry, h_tmp)
        )
        if coord_retry:
            cx, cy = coord_retry
            device.click(cx, cy)
            time.sleep(2.5)
        if not _player_aberto(device):
            print("❌ Não foi possível abrir o player do vídeo no Kwai (verifique se a tela está desbloqueada).")
            return []

    w, h = device.window_size()
    coletados: list[dict[str, Any]] = []

    for idx, tarefa in enumerate(alvo_lista, start=1):
        xml = device.dump_hierarchy()
        m = extrair_metricas_tela_player(xml)

        # Retry rápido se a barra inferior ainda estiver carregando
        if m["views"] == 0 and m["likes"] == 0:
            time.sleep(1.2)
            xml = device.dump_hierarchy()
            m = extrair_metricas_tela_player(xml)

        engajamento = (
            round(((m["likes"] + m["comments"] + m["shares"]) / m["views"]) * 100, 2)
            if m["views"] > 0
            else 0.0
        )

        duracao = round(tarefa.get("end", 0) - tarefa.get("start", 0), 1)
        registro = {
            "id": tarefa["id"],
            "title": tarefa.get("title", ""),
            "titulo_capa": tarefa.get("titulo_capa", ""),
            "duracao": duracao,
            "kwai_publicado_em": tarefa.get("kwai_publicado_em", ""),
            "views": m["views"],
            "likes": m["likes"],
            "comments": m["comments"],
            "shares": m["shares"],
            "engajamento_pct": engajamento,
            "atualizado_em": manifesto.agora_iso(),
        }
        coletados.append(registro)

        print(
            f"  [{idx:02d}/{total:02d}] 👁️ {m['views']:>5} views | ❤️ {m['likes']:>3} | "
            f"💬 {m['comments']:>2} | ↗️ {m['shares']:>2} | {engajamento:>5.2f}% | "
            f"[{tarefa['id']}] {tarefa.get('title', '')[:42]}"
        )

        valido, motivo_sanidade = validar_sanidade_metricas_kwai(coletados)
        if not valido:
            print(f"❌ Coleta abortada por validação de sanidade: {motivo_sanidade}")
            device.press("back")
            time.sleep(1.0)
            return []

        if idx < total:
            _swipe_adb(device, int(w * 0.5), int(h * 0.65), int(w * 0.5), int(h * 0.18), duration_ms=220)
            time.sleep(1.3)

    # Volta para a tela do perfil para deixar o app limpo
    device.press("back")
    time.sleep(1.0)
    return coletados


# =====================================================================
# 4. INTELIGÊNCIA, PADRÕES VENCEDORES E RELATÓRIO MARKDOWN
# =====================================================================

def extrair_selo_capa(titulo_capa: str) -> str:
    if not titulo_capa:
        return "OUTROS"
    m = re.match(r"^([A-ZÀ-Ú\s]{3,25}):", titulo_capa.strip())
    if m:
        return m.group(1).strip()
    for selo in ["UTILIDADE PÚBLICA", "ALERTA URGENTE", "RECADO DIRETO", "DEBATE QUENTE", "DENÚNCIA"]:
        if selo in titulo_capa.upper():
            return selo
    return "OUTROS"


def classificar_faixa_duracao(duracao: float) -> str:
    if duracao < 60:
        return "45s a 60s"
    elif duracao <= 75:
        return "60s a 75s"
    elif duracao <= 90:
        return "75s a 90s"
    else:
        return "90s a 100s+"


def analisar_padroes_kwai(coletados: list[dict[str, Any]]) -> dict[str, Any]:
    total_views = sum(r["views"] for r in coletados)
    total_likes = sum(r["likes"] for r in coletados)
    total_comments = sum(r["comments"] for r in coletados)
    total_shares = sum(r["shares"] for r in coletados)
    media_views = round(total_views / len(coletados), 1) if coletados else 0.0

    # Por faixa de duração
    por_duracao = defaultdict(lambda: {"views": 0, "likes": 0, "qtd": 0})
    for r in coletados:
        f = classificar_faixa_duracao(r["duracao"])
        por_duracao[f]["views"] += r["views"]
        por_duracao[f]["likes"] += r["likes"]
        por_duracao[f]["qtd"] += 1

    ranking_duracao = sorted(
        [
            {
                "faixa": f,
                "media_views": round(d["views"] / d["qtd"], 1),
                "total_views": d["views"],
                "total_likes": d["likes"],
                "qtd": d["qtd"],
            }
            for f, d in por_duracao.items()
        ],
        key=lambda x: x["media_views"],
        reverse=True,
    )

    # Por selo de capa
    por_selo = defaultdict(lambda: {"views": 0, "likes": 0, "qtd": 0})
    for r in coletados:
        s = extrair_selo_capa(r["titulo_capa"])
        por_selo[s]["views"] += r["views"]
        por_selo[s]["likes"] += r["likes"]
        por_selo[s]["qtd"] += 1

    ranking_selos = sorted(
        [
            {
                "selo": s,
                "media_views": round(d["views"] / d["qtd"], 1),
                "total_views": d["views"],
                "total_likes": d["likes"],
                "qtd": d["qtd"],
            }
            for s, d in por_selo.items()
        ],
        key=lambda x: x["media_views"],
        reverse=True,
    )

    top_videos = sorted(coletados, key=lambda x: (x["views"], x["likes"]), reverse=True)
    melhor_faixa = ranking_duracao[0]["faixa"] if ranking_duracao else "60s a 75s"
    melhores_selos = [s["selo"] for s in ranking_selos[:3] if s["selo"] != "OUTROS"] or [
        "UTILIDADE PÚBLICA",
        "ALERTA URGENTE",
    ]

    top_txt = "\n".join(
        f"  * \"{v['title']}\" ({v['views']} views, {v['likes']} likes, {v['duracao']}s, selo: {extrair_selo_capa(v['titulo_capa'])})"
        for v in top_videos[:5]
    )

    diretriz = (
        f"### 📊 INTELIGÊNCIA DE AUDIÊNCIA NO KWAI (DADOS REAIS DE {len(coletados)} CORTES):\n"
        f"- Média atual do canal no Kwai: **{media_views} views/vídeo** ({total_views} views totais, {total_likes} curtidas).\n"
        f"- Faixa de duração com maior retenção no Kwai: **{melhor_faixa}**.\n"
        f"- Selos de capa com maior tração: **{', '.join(melhores_selos)}**.\n"
        f"- Top cortes campeões de audiência no Kwai:\n{top_txt}"
    )

    return {
        "atualizado_em": manifesto.agora_iso(),
        "total_auditados": len(coletados),
        "total_views": total_views,
        "media_views": media_views,
        "total_likes": total_likes,
        "total_comments": total_comments,
        "total_shares": total_shares,
        "melhor_faixa_duracao": melhor_faixa,
        "melhores_selos": melhores_selos,
        "ranking_duracao": ranking_duracao,
        "ranking_selos": ranking_selos,
        "top_videos": top_videos[:15],
        "diretriz_retroalimentacao": diretriz,
    }


def salvar_relatorio_kwai(padroes: dict[str, Any]) -> None:
    CORTES_PRONTOS_DIR.mkdir(parents=True, exist_ok=True)
    linhas = [
        "# 📈 Relatório de Desempenho e Inteligência — Kwai",
        "",
        f"> **Perfil:** Mathilda News (`rdsdogsLover`) | **Data da Auditoria:** {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
        "",
        "---",
        "",
        "## 1. Visão Geral",
        "",
        f"- **Cortes auditados:** `{padroes['total_auditados']}`",
        f"- **Visualizações totais:** `{padroes['total_views']}` views (média: `{padroes['media_views']}` views/vídeo)",
        f"- **Curtidas totais:** `{padroes['total_likes']}`",
        f"- **Comentários:** `{padroes['total_comments']}`",
        f"- **Compartilhamentos:** `{padroes['total_shares']}`",
        "",
        "---",
        "",
        "## 2. Desempenho por Faixa de Duração",
        "",
        "| Faixa de Duração | Média Views | Total Views | Likes | Amostra |",
        "|---|---|---|---|---|",
    ]
    for d in padroes["ranking_duracao"]:
        linhas.append(
            f"| **{d['faixa']}** | **{d['media_views']}** | {d['total_views']} | {d['total_likes']} | {d['qtd']} vídeos |"
        )

    linhas.extend([
        "",
        "## 3. Desempenho por Selo de Capa",
        "",
        "| Selo / Categoria | Média Views | Total Views | Likes | Qtd |",
        "|---|---|---|---|---|",
    ])
    for s in padroes["ranking_selos"]:
        linhas.append(
            f"| **{s['selo']}** | **{s['media_views']}** | {s['total_views']} | {s['total_likes']} | {s['qtd']} vídeos |"
        )

    linhas.extend([
        "",
        "---",
        "",
        "## 4. Top Cortes Mais Assistidos no Kwai",
        "",
        "| # | Views | Likes | Com. | Comp. | Engaj. | Duração | Título |",
        "|---|---|---|---|---|---|---|---|",
    ])
    for idx, v in enumerate(padroes["top_videos"], start=1):
        linhas.append(
            f"| `#{idx}` | **{v['views']}** | {v['likes']} | {v['comments']} | {v['shares']} | {v['engajamento_pct']}% | {v['duracao']}s | {v['title']} |"
        )

    RELATORIO_KWAI_MD.write_text("\n".join(linhas), encoding="utf-8")
    print(f"📄 Relatório Kwai salvo em: {RELATORIO_KWAI_MD}")


# =====================================================================
# 5. PONTO DE ENTRADA
# =====================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Coleta métricas dos cortes publicados no Kwai via Android ADB (celular ou BlueStacks)."
    )
    parser.add_argument(
        "--limite",
        type=int,
        default=0,
        help="Quantidade máxima de vídeos recentes para auditar (0 = todos os publicados no manifesto).",
    )
    parser.add_argument(
        "--serial",
        help="Serial ou endereço TCP ADB específico (ex: 127.0.0.1:6610).",
    )
    parser.add_argument(
        "--espera-inicial",
        type=int,
        default=20,
        help="Intervalo em segundos antes de auditar para estabilização pós-publicação (padrão: 20).",
    )
    parser.add_argument(
        "--perfil",
        help="Identificador(es) esperados do perfil Kwai separados por vírgula (padrão: rdsdogsLover,Mathilda News).",
    )
    args = parser.parse_args()

    try:
        tarefas = manifesto.carregar()
    except Exception as e:
        print(f"❌ Erro ao ler manifesto: {e}")
        sys.exit(1)

    tarefas_kwai = [t for t in tarefas if t.get("publicado_kwai")]
    tarefas_kwai.sort(key=lambda x: x.get("kwai_publicado_em", ""), reverse=True)

    if not tarefas_kwai:
        print("⚠️ Nenhum corte publicado no Kwai registrado no manifesto.")
        sys.exit(0)

    if args.espera_inicial > 0:
        print(f"⏳ Aguardando {args.espera_inicial}s para estabilização pós-publicação no Kwai...")
        time.sleep(args.espera_inicial)

    identificadores = obter_identificadores_perfil(args.perfil)
    device, _serial = publicar_kwai.conectar_dispositivo(args.serial)
    coletados = coletar_metricas_kwai(
        device,
        tarefas_kwai,
        limite=args.limite,
        identificadores=identificadores,
    )

    if not coletados:
        sys.exit(1)

    valido, motivo_anomalia = validar_sanidade_metricas_kwai(coletados)
    if not valido:
        print(
            f"❌ Gravação abortada para proteger manifesto e padroes_vencedores_kwai.json: "
            f"{motivo_anomalia}"
        )
        sys.exit(1)

    # Grava no manifesto
    mapa = {c["id"]: c for c in coletados}
    for t in tarefas:
        if t.get("id") in mapa:
            c = mapa[t["id"]]
            t["metricas_kwai"] = {
                "views": c["views"],
                "likes": c["likes"],
                "comments": c["comments"],
                "shares": c["shares"],
                "engajamento_pct": c["engajamento_pct"],
                "atualizado_em": c["atualizado_em"],
            }

    manifesto.salvar(tarefas)
    print(f"💾 Manifesto atualizado com métricas do Kwai de {len(coletados)} corte(s)!")

    padroes = analisar_padroes_kwai(coletados)
    salvar_relatorio_kwai(padroes)

    PROMPTS_DIR.mkdir(parents=True, exist_ok=True)
    PADROES_KWAI_JSON.write_text(json.dumps(padroes, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"🧠 Padrões Kwai exportados em: {PADROES_KWAI_JSON}")

    print("\n===================================================")
    print("🏆 AUDITORIA KWAI CONCLUÍDA:")
    print(f"   - Cortes auditados: {padroes['total_auditados']}")
    print(f"   - Views totais: {padroes['total_views']} (média: {padroes['media_views']}/vídeo)")
    print(f"   - Curtidas: {padroes['total_likes']} | Comentários: {padroes['total_comments']} | Compartilhamentos: {padroes['total_shares']}")
    print(f"   - Melhor faixa de duração: {padroes['melhor_faixa_duracao']}")
    print(f"   - Melhores selos: {', '.join(padroes['melhores_selos'])}")
    print("===================================================\n")


if __name__ == "__main__":
    main()
