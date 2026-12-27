"""
Pipeline Automatizado do YouTube Shorts — Política Direta.

Orquestra de ponta a ponta todas as etapas de produção e publicação no YouTube:
  1.   Auditoria de métricas reais (avaliar_metricas.py) -> retroalimenta a IA
  1.5. Radar de demanda Shorts -> Longos (ponte_shorts_longos.py --radar)
  2.   Coleta de novos vídeos dos canais monitorados (download.py --monitor)
  3.   Transcrição em lote para SRT (gerador_srt.py)
  4.   Curadoria IA + Validação de Packaging CTR (analisar_srt.py --novos)
  5.   Renderização FFmpeg (cortes.py --modo <bruto16x9|5>)
  5.5. Curadoria e renderização de vídeo longo 16:9 (curadoria_longos.py --limite 1)
  6.   Publicação e agendamento sem colisões (publicar_youtube.py --todos)
  6.5. Ponte Shorts -> Longos (ponte_shorts_longos.py --aplicar)
  7.   Limpeza automática de disco (limpeza.py --ignorar-lock)

Modos de execução via --fase:
  - --fase coleta   : etapas 1..5.5 + 7 (padrão modo: bruto16x9), agendado às 08:00 e 16:00
  - --fase publicar : etapas 6..6.5 + 7 (ativa --somente-editados), agendado às 11:00 e 19:00
  - --fase completa : todas as etapas 1..7 (padrão modo: 5)

Projetado para rodar diariamente via Agendador de Tarefas do Windows,
com lockfile anti-sobreposição e logs persistentes em logs/pipeline_youtube_YYYYMMDD.log.
"""

import argparse
import atexit
import ctypes
import json
import os
import signal
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR = BASE_DIR / "logs"
LOCK_FILE = BASE_DIR / "temp" / ".pipeline_youtube.lock"
PAUSA_UPLOAD_FILE: Optional[Path] = None
LOCK_TIMEOUT_SEGUNDOS = 4 * 3600

TIMEOUT_ETAPA_PADRAO_SEG = 3600
TIMEOUTS_ETAPA_SEG: dict[str, int] = {
    "avaliar_metricas.py": 1200,
    "ponte_shorts_longos.py": 900,
    "download.py": 3600,
    "gerador_srt.py": 7200,
    "analisar_srt.py": 1800,
    "cortes.py": 3600,
    "curadoria_longos.py": 3600,
    "publicar_youtube.py": 1800,
    "limpeza.py": 600,
}

_PROC_ATUAL: Optional[subprocess.Popen] = None
_LOG_FILE_ATUAL: Optional[Path] = None
_LOCK_ADQUIRIDO_PID: Optional[int] = None
_CONSOLE_CTRL_HANDLER_REF = None


def _obter_arquivo_pausa_upload() -> Path:
    if PAUSA_UPLOAD_FILE is not None:
        return PAUSA_UPLOAD_FILE
    return LOCK_FILE.parent / "pausa_youtube_upload.json"


def _formatar_duracao_restante(segundos: float) -> str:
    total_min = max(0, int(segundos // 60))
    horas, minutos = divmod(total_min, 60)
    return f"{horas}h {minutos:02d}m"


def ativar_pausa_upload(
    horas: float,
    somente_coleta_bruta: bool = True,
    motivo: str = "",
    agora: Optional[datetime] = None,
) -> dict[str, Any]:
    if horas <= 0:
        raise ValueError("A duração da pausa deve ser maior que zero horas.")
    ref = agora if agora is not None else datetime.now().astimezone()
    ate = ref + timedelta(hours=horas)
    dados: dict[str, Any] = {
        "pausado_em": ref.isoformat(),
        "pausado_ate": ate.isoformat(),
        "duracao_horas": float(horas),
        "somente_coleta_bruta": bool(somente_coleta_bruta),
        "motivo": motivo.strip() or "Pausa temporária de upload no YouTube (mantendo download, transcrição e corte bruto).",
    }
    alvo = _obter_arquivo_pausa_upload()
    alvo.parent.mkdir(parents=True, exist_ok=True)
    alvo.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    return dados


def cancelar_pausa_upload() -> bool:
    alvo = _obter_arquivo_pausa_upload()
    if not alvo.exists():
        return False
    alvo.unlink(missing_ok=True)
    return True


def obter_pausa_upload_ativa(agora: Optional[datetime] = None) -> Optional[dict[str, Any]]:
    alvo = _obter_arquivo_pausa_upload()
    if not alvo.exists():
        return None
    try:
        dados = json.loads(alvo.read_text(encoding="utf-8"))
        pausado_ate_str = str(dados.get("pausado_ate") or "").strip()
        if not pausado_ate_str:
            return None
        dt_ate = datetime.fromisoformat(pausado_ate_str)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None

    agora_ref = agora if agora is not None else datetime.now().astimezone()
    if dt_ate.tzinfo is not None and agora_ref.tzinfo is None:
        agora_ref = agora_ref.astimezone()
    elif dt_ate.tzinfo is None and agora_ref.tzinfo is not None:
        agora_ref = agora_ref.replace(tzinfo=None)

    if agora_ref >= dt_ate:
        alvo.unlink(missing_ok=True)
        return None

    info = dict(dados)
    info["pausado_ate_dt"] = dt_ate
    info["restante_segundos"] = (dt_ate - agora_ref).total_seconds()
    info["somente_coleta_bruta"] = bool(dados.get("somente_coleta_bruta", True))
    return info


def _ler_pid_lock(lock_path: Path) -> Optional[int]:
    try:
        conteudo = lock_path.read_text(encoding="utf-8").strip()
        if not conteudo:
            return None
        primeiro = conteudo.split("|", 1)[0].strip()
        pid = int(primeiro)
        return pid if pid > 0 else None
    except (OSError, ValueError):
        return None


def _processo_ativo(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        ERROR_ACCESS_DENIED = 5
        STILL_ACTIVE = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ctypes.get_last_error() == ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_ulong(0)
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return bool(ok and exit_code.value == STILL_ACTIVE)
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _adquirir_lock() -> bool:
    global _LOCK_ADQUIRIDO_PID
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.exists():
        # Se o lock tem mais de 4 horas, considera órfão (crash anterior)
        idade_seg = datetime.now().timestamp() - LOCK_FILE.stat().st_mtime
        if idade_seg < LOCK_TIMEOUT_SEGUNDOS:
            pid_lock = _ler_pid_lock(LOCK_FILE)
            if pid_lock is not None and not _processo_ativo(pid_lock):
                print(
                    f"⚠️ Lock órfão detectado (PID {pid_lock} não está ativo). "
                    f"Substituindo {LOCK_FILE.name}...",
                    flush=True,
                )
            else:
                return False
    LOCK_FILE.write_text(f"{os.getpid()} | {datetime.now().isoformat()}", encoding="utf-8")
    _LOCK_ADQUIRIDO_PID = os.getpid()
    return True


def _liberar_lock() -> None:
    global _LOCK_ADQUIRIDO_PID
    try:
        if LOCK_FILE.exists():
            pid_lock = _ler_pid_lock(LOCK_FILE)
            if pid_lock in (None, os.getpid()):
                LOCK_FILE.unlink()
    except OSError:
        pass
    finally:
        _LOCK_ADQUIRIDO_PID = None


def _encerrar_arvore_processo(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return
        except Exception:
            pass
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _registrar_evento_interrupcao(motivo: str) -> None:
    msg = f"\n[{datetime.now().strftime('%H:%M:%S')}] 🛑 Pipeline interrompido ({motivo}). Liberando lock.\n"
    try:
        print(msg, end="", flush=True)
    except Exception:
        pass
    if _LOG_FILE_ATUAL is not None:
        try:
            with _LOG_FILE_ATUAL.open("a", encoding="utf-8") as lf:
                lf.write(msg)
                lf.flush()
        except Exception:
            pass


def _registrar_handlers_encerramento(log_file: Path) -> dict[str, Any]:
    global _LOG_FILE_ATUAL, _CONSOLE_CTRL_HANDLER_REF
    _LOG_FILE_ATUAL = log_file
    atexit.register(_liberar_lock)

    sinais_anteriores: dict[int, Any] = {}
    sinais_alvo = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        sinais_alvo.append(signal.SIGBREAK)

    def _on_signal(signum, _frame):
        proc = _PROC_ATUAL
        if proc is not None:
            _encerrar_arvore_processo(proc)
        _registrar_evento_interrupcao(f"sinal {signum}")
        _liberar_lock()
        sys.exit(130)

    for sig in sinais_alvo:
        try:
            sinais_anteriores[sig] = signal.getsignal(sig)
            signal.signal(sig, _on_signal)
        except (ValueError, OSError):
            pass

    console_cb = None
    if os.name == "nt":
        try:
            HANDLER_ROUTINE = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

            def _on_console_ctrl(ctrl_type: int) -> int:
                if ctrl_type in (0, 1, 2, 5, 6):
                    proc = _PROC_ATUAL
                    if proc is not None:
                        _encerrar_arvore_processo(proc)
                    _registrar_evento_interrupcao(f"console ctrl={ctrl_type}")
                    _liberar_lock()
                return 0

            console_cb = HANDLER_ROUTINE(_on_console_ctrl)
            kernel32 = ctypes.windll.kernel32
            if kernel32.SetConsoleCtrlHandler(console_cb, True):
                _CONSOLE_CTRL_HANDLER_REF = console_cb
            else:
                console_cb = None
        except Exception:
            console_cb = None

    return {"sinais": sinais_anteriores, "console_cb": console_cb}


def _remover_handlers_encerramento(estado: dict[str, Any]) -> None:
    global _LOG_FILE_ATUAL, _CONSOLE_CTRL_HANDLER_REF
    for sig, prev in estado.get("sinais", {}).items():
        try:
            signal.signal(sig, prev)
        except (ValueError, OSError):
            pass
    console_cb = estado.get("console_cb")
    if os.name == "nt" and console_cb is not None:
        try:
            ctypes.windll.kernel32.SetConsoleCtrlHandler(console_cb, False)
        except Exception:
            pass
    _CONSOLE_CTRL_HANDLER_REF = None
    _LOG_FILE_ATUAL = None


def _obter_timeout_etapa(cmd: list[str]) -> int:
    for tok in cmd:
        if str(tok).endswith(".py"):
            nome = Path(tok).name
            if nome in TIMEOUTS_ETAPA_SEG:
                return TIMEOUTS_ETAPA_SEG[nome]
    return TIMEOUT_ETAPA_PADRAO_SEG


def _executar_etapa(
    nome: str,
    cmd: list[str],
    log_file: Path,
    obrigatoria: bool = False,
    timeout_seg: Optional[float] = None,
) -> bool:
    global _PROC_ATUAL
    cabecalho = f"\n[{datetime.now().strftime('%H:%M:%S')}] ▶ ETAPA: {nome}\n"
    cabecalho += f"   Comando: {' '.join(cmd)}\n"
    print(cabecalho, end="", flush=True)
    with log_file.open("a", encoding="utf-8") as lf:
        lf.write(cabecalho)
        lf.flush()

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["PIPELINE_NAO_INTERATIVO"] = "1"

    limite_seg = _obter_timeout_etapa(cmd) if timeout_seg is None else timeout_seg
    expirou = threading.Event()

    proc = subprocess.Popen(
        cmd,
        cwd=str(BASE_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
    )
    _PROC_ATUAL = proc

    def _disparar_timeout() -> None:
        expirou.set()
        _encerrar_arvore_processo(proc)

    timer: Optional[threading.Timer] = None
    if limite_seg and limite_seg > 0:
        timer = threading.Timer(limite_seg, _disparar_timeout)
        timer.daemon = True
        timer.start()

    try:
        assert proc.stdout is not None
        with log_file.open("a", encoding="utf-8") as lf:
            for linha in proc.stdout:
                print(linha, end="", flush=True)
                lf.write(linha)
                lf.flush()
    finally:
        if timer is not None:
            timer.cancel()
        _PROC_ATUAL = None

    ret = proc.wait()
    if expirou.is_set():
        status_txt = f"[{datetime.now().strftime('%H:%M:%S')}] ⏱️ TIMEOUT ({int(limite_seg)}s): {nome} — processo encerrado.\n"
        print(status_txt, end="", flush=True)
        with log_file.open("a", encoding="utf-8") as lf:
            lf.write(status_txt)
            lf.flush()
        if obrigatoria:
            raise RuntimeError(f"Etapa obrigatória '{nome}' excedeu timeout de {int(limite_seg)}s.")
        return False

    status_txt = f"[{datetime.now().strftime('%H:%M:%S')}] {'✅ OK' if ret == 0 else f'⚠️ FALHOU (exit={ret})'}: {nome}\n"
    print(status_txt, end="", flush=True)
    with log_file.open("a", encoding="utf-8") as lf:
        lf.write(status_txt)
        lf.flush()

    if ret != 0 and obrigatoria:
        raise RuntimeError(f"Etapa obrigatória '{nome}' falhou com código {ret}.")
    return ret == 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Pipeline diário automatizado do YouTube Shorts.")
    parser.add_argument(
        "--fase",
        choices=["coleta", "publicar", "completa"],
        default="completa",
        help="Fase do pipeline a executar: coleta (08h/16h), publicar (11h/19h) ou completa (padrão: completa).",
    )
    parser.add_argument(
        "--modo",
        default=None,
        help="Modo de corte FFmpeg (padrão: bruto16x9 na fase coleta; 5 na fase completa).",
    )
    parser.add_argument("--modelo-whisper", default="small", help="Modelo Whisper para transcrição (padrão: small).")
    parser.add_argument("--por-dia", type=int, default=6, help="Slots por dia na grade YouTube (padrão: 6 = 08:30, 11:30, 14:30, 17:30, 20:00, 22:30).")
    parser.add_argument("--limite", type=int, default=3, help="Máximo de uploads por execução (padrão: 3 -> 2x/dia = 6 cota diária).")
    parser.add_argument("--max-cortes", type=int, default=2, help="Máximo de cortes gerados por vídeo na curadoria IA (padrão: 2).")
    parser.add_argument("--max-ops-ponte", type=int, default=3, help="Máximo de pontes Shorts -> Longos por execução (padrão: 3).")
    parser.add_argument("--somente-editados", action="store_true", help="Publica somente cortes já editados/prontos (ativado automaticamente em --fase publicar).")
    parser.add_argument("--sem-longos", action="store_true", help="Ignora vídeos longos 16:9 na etapa publicar (publica apenas Shorts).")
    parser.add_argument("--max-shorts-dia", type=int, default=0, help="Cota máxima diária de Shorts (0 desativa).")
    parser.add_argument("--max-longos-dia", type=int, default=0, help="Cota máxima diária de vídeos longos 16:9 (0 desativa).")
    parser.add_argument("--slots", type=str, default=None, help="Horários customizados em BRT separados por vírgula.")
    parser.add_argument("--sem-metricas", action="store_true", help="Pula a auditoria inicial de métricas.")
    parser.add_argument("--simular", action="store_true", help="Executa o upload final em modo --simular (dry-run).")
    parser.add_argument("--pausar-upload-horas", type=float, default=None, help="Ativa pausa auto-expirável de uploads no YouTube pelas próximas N horas (mantendo apenas download, transcrição e corte bruto).")
    parser.add_argument("--cancelar-pausa-upload", action="store_true", help="Cancela imediatamente a pausa de uploads no YouTube.")
    parser.add_argument("--status-pausa", action="store_true", help="Exibe o status atual da pausa de uploads no YouTube.")
    args = parser.parse_args()

    if args.pausar_upload_horas is not None:
        dados_pausa = ativar_pausa_upload(args.pausar_upload_horas, somente_coleta_bruta=True)
        dt_ate = datetime.fromisoformat(dados_pausa["pausado_ate"])
        print(
            f"⏸️ Pausa de upload no YouTube ativada por {args.pausar_upload_horas:g}h.\n"
            f"   Até: {dt_ate.strftime('%d/%m/%Y %H:%M:%S')} ({dados_pausa['pausado_ate']})\n"
            f"   Modo durante pausa: somente download, transcrição e corte bruto (bruto16x9).\n"
            f"   Arquivo: {_obter_arquivo_pausa_upload()}"
        )
        return

    if args.cancelar_pausa_upload:
        if cancelar_pausa_upload():
            print("✅ Pausa de upload no YouTube cancelada.")
        else:
            print("ℹ️ Nenhuma pausa de upload estava ativa.")
        return

    if args.status_pausa:
        pausa = obter_pausa_upload_ativa()
        if pausa:
            dt_ate = pausa["pausado_ate_dt"]
            restante = _formatar_duracao_restante(pausa["restante_segundos"])
            print(
                f"⏸️ Pausa de upload no YouTube ATIVA.\n"
                f"   Até: {dt_ate.strftime('%d/%m/%Y %H:%M:%S')} ({pausa['pausado_ate']})\n"
                f"   Tempo restante: {restante}\n"
                f"   Somente coleta bruta: {pausa['somente_coleta_bruta']}"
            )
        else:
            print("▶️ Pausa de upload no YouTube INATIVA.")
        return

    pausa_ativa = obter_pausa_upload_ativa()
    somente_coleta_bruta = bool(pausa_ativa and pausa_ativa.get("somente_coleta_bruta", True))
    modo_resolvido = (
        args.modo
        if args.modo is not None
        else ("bruto16x9" if (args.fase == "coleta" or somente_coleta_bruta) else "5")
    )
    somente_editados = args.somente_editados or args.fase == "publicar"

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOGS_DIR / f"pipeline_youtube_{datetime.now().strftime('%Y%m%d')}.log"

    if not _adquirir_lock():
        msg = f"[{datetime.now().strftime('%H:%M:%S')}] ⏸️ Outra instância do pipeline_youtube já está em execução. Abortando.\n"
        print(msg, end="")
        with log_file.open("a", encoding="utf-8") as lf:
            lf.write(msg)
        sys.exit(0)

    py = sys.executable
    banner = (
        "\n=========================================================================\n"
        f"🚀 PIPELINE YOUTUBE INICIADO — {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n"
        f"   FASE: {args.fase.upper()}\n"
    )
    if pausa_ativa:
        dt_ate = pausa_ativa["pausado_ate_dt"]
        restante = _formatar_duracao_restante(pausa_ativa["restante_segundos"])
        banner += (
            f"   ⏸️ PAUSA DE UPLOAD ATIVA até {dt_ate.strftime('%d/%m/%Y %H:%M:%S')} "
            f"(restam {restante}) — modo somente download/transcrição/corte bruto\n"
        )
    banner += "=========================================================================\n"
    print(banner, end="", flush=True)
    with log_file.open("a", encoding="utf-8") as lf:
        lf.write(banner)

    estado_handlers = _registrar_handlers_encerramento(log_file)
    try:
        if args.fase in ("coleta", "completa"):
            if somente_coleta_bruta:
                msg_pausa_coleta = (
                    f"[{datetime.now().strftime('%H:%M:%S')}] ⏸️ Pausa ativa: pulando etapas "
                    "1/7 (avaliar_metricas.py) e 1.5/7 (radar Shorts -> Longos).\n"
                )
                print(msg_pausa_coleta, end="", flush=True)
                with log_file.open("a", encoding="utf-8") as lf:
                    lf.write(msg_pausa_coleta)
            else:
                if not args.sem_metricas:
                    _executar_etapa(
                        "1/7 Auditoria de Métricas e Retroalimentação (YouTube)",
                        [py, "avaliar_metricas.py", "--silencioso"],
                        log_file,
                    )

                cmd_radar = [py, "ponte_shorts_longos.py", "--radar"]
                if args.simular:
                    cmd_radar.append("--simular")
                _executar_etapa(
                    "1.5/7 Radar de Demanda Shorts -> Longos",
                    cmd_radar,
                    log_file,
                )

            _executar_etapa(
                "2/7 Monitoramento e Download de Novos Vídeos",
                [py, "download.py", "--monitor"],
                log_file,
            )

            _executar_etapa(
                "3/7 Transcrição Automática em Lote (Whisper)",
                [py, "gerador_srt.py", args.modelo_whisper],
                log_file,
            )

            _executar_etapa(
                "4/7 Curadoria IA + Validação Packaging CTR (Gemini)",
                [py, "analisar_srt.py", "--novos", "--max-cortes", str(args.max_cortes)],
                log_file,
            )

            _executar_etapa(
                f"5/7 Renderização FFmpeg (Modo {modo_resolvido})",
                [py, "cortes.py", "--modo", str(modo_resolvido)],
                log_file,
            )

            if somente_coleta_bruta:
                msg_pausa_longo = (
                    f"[{datetime.now().strftime('%H:%M:%S')}] ⏸️ Pausa ativa: pulando etapa "
                    "5.5/7 (curadoria_longos.py).\n"
                )
                print(msg_pausa_longo, end="", flush=True)
                with log_file.open("a", encoding="utf-8") as lf:
                    lf.write(msg_pausa_longo)
            else:
                cmd_longo = [py, "curadoria_longos.py", "--limite", "1"]
                if args.simular:
                    cmd_longo.append("--simular")
                _executar_etapa(
                    "5.5/7 Curadoria e Renderização de Vídeo Longo 16:9",
                    cmd_longo,
                    log_file,
                )

        if args.fase in ("publicar", "completa"):
            if pausa_ativa:
                dt_ate = pausa_ativa["pausado_ate_dt"]
                msg_pausa_pub = (
                    f"[{datetime.now().strftime('%H:%M:%S')}] ⏸️ Upload no YouTube PAUSADO até "
                    f"{dt_ate.strftime('%d/%m/%Y %H:%M:%S')} — pulando etapas 6/7 (publicar_youtube.py) "
                    "e 6.5/7 (ponte_shorts_longos.py --aplicar).\n"
                )
                print(msg_pausa_pub, end="", flush=True)
                with log_file.open("a", encoding="utf-8") as lf:
                    lf.write(msg_pausa_pub)
            else:
                cmd_pub = [
                    py, "publicar_youtube.py",
                    "--todos",
                    "--por-dia", str(args.por_dia),
                    "--limite", str(args.limite),
                ]
                if somente_editados:
                    cmd_pub.append("--somente-editados")
                if args.sem_longos:
                    cmd_pub.append("--sem-longos")
                if args.max_shorts_dia > 0:
                    cmd_pub.extend(["--max-shorts-dia", str(args.max_shorts_dia)])
                if args.max_longos_dia > 0:
                    cmd_pub.extend(["--max-longos-dia", str(args.max_longos_dia)])
                if args.slots:
                    cmd_pub.extend(["--slots", args.slots])
                if args.simular:
                    cmd_pub.append("--simular")

                _executar_etapa(
                    f"6/7 Publicação e Agendamento Anti-Canibalização (YouTube, máx {args.limite})",
                    cmd_pub,
                    log_file,
                )

                cmd_ponte = [
                    py, "ponte_shorts_longos.py",
                    "--aplicar",
                    "--max-ops", str(args.max_ops_ponte),
                ]
                if args.simular:
                    cmd_ponte.append("--simular")
                _executar_etapa(
                    f"6.5/7 Ponte Shorts -> Longos (descrição + playlist + checklist Studio, máx {args.max_ops_ponte})",
                    cmd_ponte,
                    log_file,
                )

        if pausa_ativa and args.fase == "publicar":
            msg_pausa_limp = (
                f"[{datetime.now().strftime('%H:%M:%S')}] ⏸️ Pausa ativa na fase PUBLICAR: "
                "pulando etapa 7/7 (limpeza.py).\n"
            )
            print(msg_pausa_limp, end="", flush=True)
            with log_file.open("a", encoding="utf-8") as lf:
                lf.write(msg_pausa_limp)
        else:
            cmd_limp = [py, "limpeza.py", "--ignorar-lock"]
            if args.simular:
                cmd_limp.append("--simular")
            _executar_etapa(
                "7/7 Limpeza de Disco (originais processados, cortes finalizados e temporários)",
                cmd_limp,
                log_file,
            )
    finally:
        _remover_handlers_encerramento(estado_handlers)
        _liberar_lock()
        rodape = (
            "\n=========================================================================\n"
            f"🏁 PIPELINE YOUTUBE FINALIZADO — {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n"
            f"📄 Log completo: {log_file}\n"
            "=========================================================================\n"
        )
        print(rodape, end="", flush=True)
        with log_file.open("a", encoding="utf-8") as lf:
            lf.write(rodape)
            lf.flush()


if __name__ == "__main__":
    main()
