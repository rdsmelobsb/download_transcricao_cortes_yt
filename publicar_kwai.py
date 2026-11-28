"""
Publicador de Vídeos no Kwai via Android (ADB + uiautomator2).

Conecta ao celular Android (via USB) ou emulador com ADB ativado, seleciona
os melhores cortes usando o Motor de Pontuação Inteligente (Score Kwai),
envia o arquivo .mp4 para a galeria do aparelho e automatiza a postagem no app Kwai.
"""

import argparse
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

import adbutils
import uiautomator2 as u2

import manifesto
import ponderador_fila

# =====================================================================
# 1. CONFIGURAÇÕES GERAIS
# =====================================================================

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
KWAI_PACKAGE = "com.kwai.video"
KWAI_SHARE_ACTIVITY = "com.kwai.video/com.kscorp.oversea.platform.router.ui.UriRouterActivity"
ANDROID_DEST_DIR = "/sdcard/Movies/MathildaNews"


# =====================================================================
# 2. MOTOR DE PONTUAÇÃO INTELIGENTE (SCORE KWAI)
# =====================================================================

def calcular_score_kwai(tarefa: dict[str, Any]) -> float:
    """
    Pontua o potencial de viralização e retenção do corte especificamente no Kwai:
    - Faixa de duração ideal (45s a 75s): pontuação máxima
    - Gatilhos de impacto no título de capa (urgência, dinheiro, denúncia, utilidade)
    - Presença de CTA para grupos / compartilhamento
    """
    score = 50.0

    duracao = tarefa.get("end", 0) - tarefa.get("start", 0)
    if 45 <= duracao <= 75:
        score += 30.0
    elif 75 < duracao <= 95:
        score += 20.0
    elif 35 <= duracao < 45:
        score += 15.0
    else:
        score += 5.0

    capa = tarefa.get("titulo_capa", "").upper()
    if any(g in capa for g in ["ALERTA URGENTE", "DENÚNCIA", "GRAVE", "ESCÂNDALO"]):
        score += 20.0
    elif any(g in capa for g in ["RECADO DIRETO", "DEBATE QUENTE", "ESMAGA", "REBATE"]):
        score += 18.0
    elif any(g in capa for g in ["UTILIDADE PÚBLICA", "BOLSO", "R$", "SALÁRIO", "BENEFÍCIO"]):
        score += 15.0

    texto = tarefa.get("texto_publicacao", "").lower()
    if "grupo" in texto or "compartilhe" in texto:
        score += 5.0

    # Bônus/penalidade por afinidade editorial e packaging CTR
    nota_afin = tarefa.get("nota_afinidade")
    if nota_afin is not None:
        score += (float(nota_afin) - 75.0) * 0.8

    pack_score = tarefa.get("packaging_score")
    if pack_score is not None:
        score += (float(pack_score) - 80.0) * 0.3

    # Bônus térmico do ponderador de fila (breaking news, lives, figuras de alto apelo)
    temp_pauta = ponderador_fila.calcular_temperatura_pauta(tarefa)
    score += (temp_pauta - 50.0) * 0.4

    # Bônus por frescor temporal (prioriza notícias recentes sobre estoque antigo)
    idade_h = ponderador_fila.calcular_idade_horas(tarefa)
    frescor = ponderador_fila.calcular_frescor(idade_h)
    score += (frescor - 50.0) * 0.3

    return round(score, 1)


def selecionar_melhores_cortes(
    tarefas_disponiveis: list[dict[str, Any]],
    quantidade: int = 3
) -> list[dict[str, Any]]:
    """
    Classifica os cortes pelo Score Kwai garantindo diversidade temática
    (evita selecionar múltiplos cortes da mesma notícia no mesmo dia).
    """
    for t in tarefas_disponiveis:
        t["_kwai_score"] = calcular_score_kwai(t)

    ordenadas = sorted(tarefas_disponiveis, key=lambda x: x["_kwai_score"], reverse=True)

    selecionadas = []
    videos_usados = set()

    for t in ordenadas:
        v_origem = t.get("video_path")
        if v_origem not in videos_usados:
            selecionadas.append(t)
            videos_usados.add(v_origem)
            if len(selecionadas) == quantidade:
                break

    if len(selecionadas) < quantidade:
        for t in ordenadas:
            if t not in selecionadas:
                selecionadas.append(t)
                if len(selecionadas) == quantidade:
                    break

    return selecionadas


# =====================================================================
# 3. CONEXÃO ANDROID (ADB + UIAUTOMATOR2) E TRANSFERÊNCIA DE VÍDEO
# =====================================================================

BLUESTACKS_PORTAS_FALLBACK = ["127.0.0.1:6610", "127.0.0.1:5555"]


def _descobrir_enderecos_emulador() -> list[str]:
    """Lê portas ADB do bluestacks.conf (se existir) e combina com os fallbacks."""
    enderecos: list[str] = []
    for conf_path in (
        Path(r"C:\ProgramData\BlueStacks_nxt\bluestacks.conf"),
        Path(r"C:\ProgramData\BlueStacks\bluestacks.conf"),
    ):
        if conf_path.exists():
            try:
                texto = conf_path.read_text(encoding="utf-8", errors="ignore")
                for porta in re.findall(r'adb_port="(\d+)"', texto):
                    addr = f"127.0.0.1:{porta}"
                    if addr not in enderecos:
                        enderecos.append(addr)
            except OSError:
                pass
    for addr in BLUESTACKS_PORTAS_FALLBACK:
        if addr not in enderecos:
            enderecos.append(addr)
    return enderecos


def conectar_dispositivo(serial: Optional[str] = None):
    """
    Conecta ao dispositivo Android autorizado via ADB (USB ou emulador TCP como BlueStacks).
    Se nenhum aparelho USB estiver conectado, tenta reconectar automaticamente nas portas
    do BlueStacks.
    """
    if serial and ":" in serial:
        try:
            adbutils.adb.connect(serial, timeout=5.0)
        except Exception:
            pass

    dispositivos = adbutils.adb.list()
    autorizados = [d for d in dispositivos if d.state == "device"]

    if not autorizados and not serial:
        for addr in _descobrir_enderecos_emulador():
            try:
                resp = adbutils.adb.connect(addr, timeout=3.0)
                if "connected" in (resp or "").lower():
                    print(f"🔌 Emulador ADB detectado automaticamente em {addr}")
                    break
            except Exception:
                continue
        dispositivos = adbutils.adb.list()
        autorizados = [d for d in dispositivos if d.state == "device"]

    if not autorizados:
        if dispositivos:
            print("⚠️ Dispositivo detectado, mas ainda não autorizado:")
            for d in dispositivos:
                print(f"   - {d.serial} ({d.state})")
            print("-> Desbloqueie o celular e toque em 'Permitir depuração USB'.")
        else:
            print("❌ Nenhum dispositivo Android conectado via ADB.")
            print("-> Conecte o celular via cabo USB (ou abra o BlueStacks com ADB ativado).")
        sys.exit(1)

    alvo = serial or autorizados[0].serial
    print(f"📱 Conectando ao dispositivo Android: {alvo} ...")
    device = u2.connect(alvo)
    device.screen_on()
    return device, alvo


def enviar_video_para_android(serial: str, caminho_local: Path) -> tuple[str, str]:
    """
    Envia o arquivo .mp4 para o celular via ADB push, dispara o MediaScanner
    e consulta o MediaStore do Android para retornar (caminho_remoto, content_uri)
    exclusivo deste arquivo exato (impossível confundir com duplicatas na galeria).
    """
    adb_exe = adbutils.adb_path()
    destino_remoto = f"{ANDROID_DEST_DIR}/{caminho_local.name}"

    subprocess.run(
        [adb_exe, "-s", serial, "shell", "mkdir", "-p", ANDROID_DEST_DIR],
        check=True,
        capture_output=True,
    )

    print(f"📲 Enviando '{caminho_local.name}' para o celular...")
    subprocess.run(
        [adb_exe, "-s", serial, "push", str(caminho_local.resolve()), destino_remoto],
        check=True,
    )

    # Notifica o Android MediaStore para indexar o vídeo
    subprocess.run(
        [
            adb_exe, "-s", serial, "shell", "am", "broadcast",
            "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
            "-d", f"file://{destino_remoto}",
        ],
        check=False,
        capture_output=True,
    )

    # Aguarda o MediaStore indexar e devolver o _id exato deste arquivo
    content_uri = ""
    for _ in range(15):
        q = subprocess.run(
            [
                adb_exe, "-s", serial, "shell", "content", "query",
                "--uri", "content://media/external/video/media",
                "--projection", "_id:_display_name",
                "--where", f"\"_display_name='{caminho_local.name}'\"",
            ],
            capture_output=True,
            text=True,
        )
        m = re.search(r"_id=(\d+)", q.stdout)
        if m:
            content_uri = f"content://media/external/video/media/{m.group(1)}"
            break
        time.sleep(1)

    if not content_uri:
        raise RuntimeError(
            f"O Android MediaStore não indexou '{caminho_local.name}' a tempo."
        )

    print(f"🆔 Vídeo indexado no MediaStore: {content_uri}")
    return destino_remoto, content_uri


def remover_video_temporario_android(serial: str, destino_remoto: str) -> None:
    """Remove o .mp4 temporário da pasta MathildaNews no celular após publicar."""
    adb_exe = adbutils.adb_path()
    subprocess.run(
        [adb_exe, "-s", serial, "shell", "rm", "-f", destino_remoto],
        check=False,
        capture_output=True,
    )


# =====================================================================
# 4. FORMATAÇÃO DA LEGENDA E INTERAÇÃO COM O APP KWAI
# =====================================================================

def formatar_legenda_kwai(tarefa: dict[str, Any]) -> str:
    """Prepara o texto de publicação e hashtags otimizado para o canal Mathilda News no Kwai."""
    titulo = tarefa.get("title", "")
    capa = tarefa.get("titulo_capa", "")
    hashtags_brutas = tarefa.get("hashtags", "#MathildaNews #Notícias #Brasil")
    # Adapta a hashtag principal do YouTube (#PolíticaDireta) para a marca do Kwai (#MathildaNews)
    hashtags = re.sub(r"#pol[ií]ticadireta\b", "#MathildaNews", hashtags_brutas, flags=re.IGNORECASE)
    if "#mathildanews" not in hashtags.lower():
        hashtags = f"#MathildaNews {hashtags}".strip()

    partes = []
    if capa:
        partes.append(capa)
    elif titulo:
        partes.append(titulo)

    texto = tarefa.get("texto_publicacao", "")
    citacoes = re.findall(r'"([^"]*)"', texto)
    if citacoes:
        partes.append(f'"{citacoes[0][:150]}..."')

    partes.append(f"\n{hashtags}")
    return "\n\n".join(partes)[:500]


def _tela_publicacao_aberta(device) -> bool:
    """Verifica se o Kwai ainda está na tela de publicação (antes do envio efetivo)."""
    try:
        return (
            device(text="Editar capa").exists
            or device(textContains="Adicionar local").exists
            or device(textContains="Permitir duetos").exists
        )
    except Exception:
        return False


def _clicar_botao_publicar(device, timeout: float = 8.0) -> bool:
    """
    Localiza e aciona o botão laranja 'Publicar' na parte inferior da tela.
    Evita clicar por engano no título 'Publicar' da barra superior.
    """
    fim = time.time() + timeout
    info_tela = device.info
    altura_tela = info_tela.get("displayHeight", 1920)
    limite_superior = int(altura_tela * 0.45)

    while time.time() < fim:
        # 1. Tenta pelos resource-ids conhecidos do botão inferior
        for rid in ("com.kwai.video.basis:id/post", "com.kwai.video.ca_product:id/post"):
            el = device(resourceId=rid)
            if el.exists:
                bounds = el.info.get("bounds", {})
                if bounds.get("top", 0) >= limite_superior:
                    cx = (bounds["left"] + bounds["right"]) // 2
                    cy = (bounds["top"] + bounds["bottom"]) // 2
                    device.click(cx, cy)
                    return True

        # 2. Fallback por texto: pega especificamente o elemento 'Publicar' mais abaixo na tela
        candidatos = []
        for match in device(text="Publicar"):
            try:
                bounds = match.info.get("bounds", {})
                if bounds.get("top", 0) >= limite_superior:
                    candidatos.append(bounds)
            except Exception:
                continue

        if not candidatos:
            for match in device(textContains="Publicar"):
                try:
                    bounds = match.info.get("bounds", {})
                    if bounds.get("top", 0) >= limite_superior:
                        candidatos.append(bounds)
                except Exception:
                    continue

        if candidatos:
            # Escolhe o mais inferior (botão laranja no rodapé)
            alvo = max(candidatos, key=lambda b: b.get("bottom", 0))
            cx = (alvo["left"] + alvo["right"]) // 2
            cy = (alvo["top"] + alvo["bottom"]) // 2
            device.click(cx, cy)
            return True

        time.sleep(0.5)
    return False


def clicar_por_id_ou_texto(
    device,
    resource_id: Optional[str] = None,
    textos: Optional[list[str]] = None,
    timeout: float = 8.0,
) -> bool:
    """Procura e clica preferencialmente pelo resource-id nativo do Kwai, com fallback por texto."""
    fim = time.time() + timeout
    while time.time() < fim:
        if resource_id:
            el = device(resourceId=resource_id)
            if el.exists:
                el.click()
                return True
        for txt in (textos or []):
            el = device(textContains=txt)
            if el.exists:
                el.click()
                return True
            el_desc = device(descriptionContains=txt)
            if el_desc.exists:
                el_desc.click()
                return True
        time.sleep(0.5)
    return False


def localizar_arquivo_corte(tarefa: dict[str, Any]) -> Optional[Path]:
    if tarefa.get("arquivo_final"):
        candidato = BASE_DIR / tarefa["arquivo_final"]
        if candidato.exists():
            return candidato
    id_tarefa = tarefa["id"]
    for p in OUTPUT_DIR.glob(f"corte_{id_tarefa}_*"):
        if p.suffix.lower() == ".mp4":
            return p
    return None


def publicar_no_app_kwai(
    device,
    serial: str,
    tarefa: dict[str, Any],
    apenas_preparar: bool = False,
) -> tuple[bool, Optional[str]]:
    """
    Envia o vídeo ao celular, obtém o content:// URI exato no MediaStore e
    dispara o Intent nativo ACTION_SEND diretamente para o Kwai (sem abrir galeria
    e sem risco de duplicar ou selecionar vídeo errado).
    Retorna (sucesso: bool, destino_remoto: Optional[str]).
    """
    caminho_video = localizar_arquivo_corte(tarefa)
    if not caminho_video or not caminho_video.exists():
        print(f"❌ Erro [{tarefa['id']}]: Arquivo de vídeo renderizado não encontrado!")
        return False, None

    legenda = formatar_legenda_kwai(tarefa)

    # 1. Envia o vídeo para o celular e obtém o content:// URI exclusivo dele
    destino_remoto, content_uri = enviar_video_para_android(serial, caminho_video)

    # 2. Copia a legenda com acentos perfeitos para a área de transferência do Android
    device.set_clipboard(legenda, "legenda_kwai")
    print("📋 Legenda copiada para a área de transferência do celular!")

    # 3. Compartilha o vídeo EXATO direto para o Kwai via Android ACTION_SEND
    print(f"🚀 Compartilhando vídeo exato direto para o Kwai ({KWAI_SHARE_ACTIVITY})...")
    device.app_stop(KWAI_PACKAGE)
    time.sleep(1)

    adb_exe = adbutils.adb_path()
    subprocess.run(
        [
            adb_exe, "-s", serial, "shell", "am", "start",
            "-a", "android.intent.action.SEND",
            "-t", "video/mp4",
            "--eu", "android.intent.extra.STREAM", content_uri,
            "-n", KWAI_SHARE_ACTIVITY,
            "-f", "0x1",  # FLAG_GRANT_READ_URI_PERMISSION
        ],
        check=True,
        capture_output=True,
    )
    time.sleep(4)

    # 4. Tela de corte/ajuste inicial ('Próximo' -> v_cut_next)
    if clicar_por_id_ou_texto(
        device,
        resource_id="com.kwai.video.ca_product:id/v_cut_next",
        textos=["Próximo", "Avançar"],
        timeout=20.0,
    ):
        print("✂️  Tela de corte confirmada ('Próximo'). Aguardando processamento do vídeo...")
        time.sleep(3)

        # Aguarda o 'Processando...' terminar (essencial no BlueStacks/emuladores)
        fim_proc = time.time() + 120.0
        while time.time() < fim_proc:
            try:
                em_proc = (
                    device(resourceId="com.kwai.video.basis:id/tv_loading").exists
                    or device(textContains="Processando").exists
                )
            except Exception:
                time.sleep(2.0)
                continue
            if em_proc:
                time.sleep(2.0)
            else:
                break
        time.sleep(2)

    # 5. Remove música de fundo automática caso o Kwai tenha anexado na tela de edição
    if clicar_por_id_ou_texto(
        device,
        resource_id="com.kwai.video.basis_extension:id/music_close_view",
        timeout=3.5,
    ):
        print("🔇 Música automática removida para preservar o áudio original.")
        time.sleep(1)

    # 6. Avança da tela de edição para a tela de publicação ('Próximo' -> edit_next_button)
    if not clicar_por_id_ou_texto(
        device,
        resource_id="com.kwai.video.ca_product:id/edit_next_button",
        textos=["Próximo", "Avançar"],
        timeout=45.0,
    ):
        print("⚠️ Botão 'Próximo' não encontrado na tela de edição.")
        return False, destino_remoto
    time.sleep(3)

    # 7. Aguarda a tela de publicação carregar e cola a legenda (Ctrl+V / KEYCODE_PASTE)
    campo_texto = None
    fim_espera = time.time() + 45.0
    while time.time() < fim_espera:
        for seletor in (
            device(resourceId="com.kwai.video.basis:id/editor"),
            device(textContains="Descreva sua publicação"),
            device(className="android.widget.EditText"),
        ):
            if seletor.exists:
                campo_texto = seletor
                break
        if campo_texto is not None:
            break
        time.sleep(0.5)

    if campo_texto is not None:
        campo_texto.click()
        time.sleep(1)
        device.shell("input keyevent 279")  # KEYCODE_PASTE
        time.sleep(1.5)

        try:
            editor_real = device(resourceId="com.kwai.video.basis:id/editor")
            if editor_real.exists:
                texto_atual = (editor_real.get_text() or "").strip()
            else:
                texto_atual = (campo_texto.get_text() or "").strip()
            if not texto_atual or "Descreva sua publicação" in texto_atual:
                (editor_real if editor_real.exists else campo_texto).set_text(legenda)
                time.sleep(1)
        except Exception:
            # Se o seletor por placeholder sumiu após o Ctrl+V, significa que a legenda foi colada!
            pass

        print("✍️ Legenda e hashtags coladas na tela de publicação do Kwai!")
        device.press("back")  # Recolhe o teclado para liberar o botão Publicar
        time.sleep(1.5)
    else:
        print("⚠️ Campo de legenda não encontrado (a legenda já está no Ctrl+V do celular).")

    if apenas_preparar:
        print("⏸️  Modo --preparar ativo: revise na tela do celular e toque em 'Publicar' manualmente.")
        return True, destino_remoto

    # 8. Clica no botão inferior 'Publicar' (evitando o cabeçalho 'Publicar') e valida saída da tela
    if _clicar_botao_publicar(device, timeout=8.0):
        time.sleep(3.5)
        if _tela_publicacao_aberta(device):
            # Uma segunda tentativa caso o primeiro toque tenha apenas fechado algum foco
            _clicar_botao_publicar(device, timeout=4.0)
            time.sleep(4.0)

        if _tela_publicacao_aberta(device):
            print("❌ Botão 'Publicar' não confirmou o envio (tela de publicação continuou aberta). Corte NÃO marcado como publicado.")
            return False, destino_remoto

        print("✅ Botão 'Publicar' acionado e envio confirmado no Kwai! Aguardando processamento...")
        time.sleep(6)
        remover_video_temporario_android(serial, destino_remoto)
        return True, destino_remoto

    print("⚠️ Botão 'Publicar' não localizado automaticamente. Finalize tocando em Publicar no celular.")
    return False, destino_remoto


def inspecionar_tela(device) -> None:
    """Imprime os textos e resource-ids visíveis na tela atual do celular (útil para calibração)."""
    xml = device.dump_hierarchy()
    itens = re.findall(r'text="([^"]+)"[^>]*resource-id="([^"]*)"', xml)
    print("\n=== ELEMENTOS VISÍVEIS NA TELA ATUAL ===")
    vistos = set()
    for txt, rid in itens:
        chave = (txt.strip(), rid.strip())
        if chave[0] and chave not in vistos:
            vistos.add(chave)
            print(f" - text='{chave[0]}' | id='{chave[1]}'")
    print("========================================\n")


# =====================================================================
# 5. PONTO DE PARTIDA DO PROGRAMA
# =====================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Publicador inteligente de vídeos no Kwai via Android (ADB + uiautomator2)."
    )
    parser.add_argument(
        "--top",
        type=int,
        default=3,
        help="Quantidade dos melhores cortes para selecionar (padrão: 3).",
    )
    parser.add_argument(
        "--preparar",
        action="store_true",
        help="Envia o vídeo, abre o Kwai e preenche a legenda, mas pausa antes de clicar em Publicar.",
    )
    parser.add_argument(
        "--inspecionar",
        action="store_true",
        help="Mostra os botões/textos da tela atual do celular (para calibração).",
    )
    parser.add_argument(
        "--serial",
        help="Serial específico do dispositivo ADB (opcional).",
    )
    parser.add_argument(
        "-y",
        "--sim",
        action="store_true",
        help="Confirma automaticamente o envio sem pedir input no terminal.",
    )
    parser.add_argument(
        "--ids",
        nargs="+",
        help="Lista de IDs específicos para postar (ex: --ids OE3peSOZkmM_1 AQ3eQsPH_r4_3).",
    )

    args = parser.parse_args()
    device, serial = conectar_dispositivo(args.serial)

    if args.inspecionar:
        inspecionar_tela(device)
        sys.exit(0)

    try:
        tarefas = manifesto.carregar()
    except Exception as e:
        print(f"❌ Erro ao ler manifesto: {e}")
        sys.exit(1)

    if args.ids:
        por_id = {t.get("id"): t for t in tarefas}
        selecionadas = []
        for cid in args.ids:
            t = por_id.get(cid)
            if not t:
                print(f"⚠️ Corte '{cid}' não encontrado no manifesto.")
                continue
            if localizar_arquivo_corte(t) is None:
                print(f"⚠️ Arquivo .mp4 do corte '{cid}' não encontrado em cortes_prontos/.")
                continue
            t["_kwai_score"] = calcular_score_kwai(t)
            selecionadas.append(t)

        if not selecionadas:
            print("⚠️ Nenhum dos IDs informados está disponível para envio no Kwai.")
            sys.exit(0)
    else:
        disponiveis = [
            t for t in tarefas
            if t.get("status") in [manifesto.STATUS_RENDERIZADO, manifesto.STATUS_PUBLICADO]
            and t.get("tipo") != "longo"
            and not t.get("publicado_kwai", False)
            and t.get("categoria_editorial") != "FORA_DO_NICHO"
            and (t.get("nota_afinidade") is None or int(t.get("nota_afinidade")) >= 75)
            and localizar_arquivo_corte(t) is not None
        ]

        if not disponiveis:
            print("⚠️ Nenhum corte renderizado pendente de publicação no Kwai!")
            sys.exit(0)

        selecionadas = selecionar_melhores_cortes(disponiveis, quantidade=args.top)

    print("===================================================")
    print("      RANKING DE MELHORES CORTES PARA O KWAI       ")
    print("===================================================")
    for idx, t in enumerate(selecionadas, start=1):
        duracao = round(t.get("end", 0) - t.get("start", 0), 1)
        print(f"[{idx}] ⭐ {t['_kwai_score']} pts | {duracao}s | {t['id']}")
        print(f"    📌 {t['title']}")
        print(f"    🖼️  {t.get('titulo_capa', '')}")
    print("===================================================")
    if not args.sim:
        confirma = input(f"Deseja iniciar o envio dos TOP {len(selecionadas)} cortes no celular? [S/n]: ").strip().lower()
        if confirma not in ["", "s", "sim"]:
            print("Operação cancelada.")
            sys.exit(0)

    postados = 0
    for idx, tarefa in enumerate(selecionadas, start=1):
        sucesso = False
        destino_remoto = None
        try:
            sucesso, destino_remoto = publicar_no_app_kwai(
                device,
                serial,
                tarefa,
                apenas_preparar=args.preparar,
            )
        except Exception as exc:
            print(f"⚠️ Erro de conexão/UI ao publicar [{tarefa['id']}]: {exc}")
            sucesso = False

        if sucesso:
            marcar = False
            if not args.preparar:
                marcar = True
            else:
                resp = input(
                    f"\n📱 Você concluiu a publicação de [{tarefa['id']}] no celular? Deseja marcar como publicado? [S/n]: "
                ).strip().lower()
                if resp in ["", "s", "sim"]:
                    marcar = True
                    if destino_remoto:
                        remover_video_temporario_android(serial, destino_remoto)

            if marcar:
                kwai_em = manifesto.agora_iso()
                tarefa["publicado_kwai"] = True
                tarefa["kwai_publicado_em"] = kwai_em
                manifesto.atualizar_tarefa(
                    tarefa["id"],
                    {"publicado_kwai": True, "kwai_publicado_em": kwai_em},
                )
                postados += 1
                print(f"✅ Corte [{tarefa['id']}] registrado como publicado no manifesto!")

            if not args.preparar and idx < len(selecionadas):
                intervalo = random.randint(120, 240)
                print(f"\n☕ Aguardando {intervalo}s antes do próximo envio (proteção anti-bot)...")
                time.sleep(intervalo)
        else:
            # Limpa estado do app e reconecta o uiautomator2 para não derrubar o restante do lote
            if destino_remoto:
                remover_video_temporario_android(serial, destino_remoto)
            try:
                subprocess.run(
                    [obter_executavel_adb(), "-s", serial, "shell", "am", "force-stop", KWAI_PACKAGE],
                    capture_output=True,
                    timeout=10,
                )
            except Exception:
                pass
            time.sleep(4)
            try:
                device = u2.connect(serial)
                print(f"🔄 Sessão ADB/UI reconectada ({serial}). Seguindo para o próximo corte...")
            except Exception as recon_err:
                print(f"❌ Falha ao reconectar ADB ({serial}): {recon_err}")
                break

    print("===================================================")
    print(f"🏁 Finalizado! {postados} vídeo(s) publicado(s) no Kwai.")
    print("===================================================")


if __name__ == "__main__":
    main()
