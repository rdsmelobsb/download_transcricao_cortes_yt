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
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR = BASE_DIR / "logs"
LOCK_FILE = BASE_DIR / "temp" / ".pipeline_youtube.lock"
LOCK_TIMEOUT_SEGUNDOS = 4 * 3600


def _adquirir_lock() -> bool:
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.exists():
        # Se o lock tem mais de 4 horas, considera órfão (crash anterior)
        idade_seg = datetime.now().timestamp() - LOCK_FILE.stat().st_mtime
        if idade_seg < LOCK_TIMEOUT_SEGUNDOS:
            return False
    LOCK_FILE.write_text(f"{os.getpid()} | {datetime.now().isoformat()}", encoding="utf-8")
    return True


def _liberar_lock() -> None:
    try:
        if LOCK_FILE.exists():
            LOCK_FILE.unlink()
    except OSError:
        pass


def _executar_etapa(nome: str, cmd: list[str], log_file: Path, obrigatoria: bool = False) -> bool:
    cabecalho = f"\n[{datetime.now().strftime('%H:%M:%S')}] ▶ ETAPA: {nome}\n"
    cabecalho += f"   Comando: {' '.join(cmd)}\n"
    print(cabecalho, end="", flush=True)
    with log_file.open("a", encoding="utf-8") as lf:
        lf.write(cabecalho)

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    proc = subprocess.Popen(
        cmd,
        cwd=str(BASE_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )

    assert proc.stdout is not None
    with log_file.open("a", encoding="utf-8") as lf:
        for linha in proc.stdout:
            print(linha, end="", flush=True)
            lf.write(linha)

    ret = proc.wait()
    status_txt = f"[{datetime.now().strftime('%H:%M:%S')}] {'✅ OK' if ret == 0 else f'⚠️ FALHOU (exit={ret})'}: {nome}\n"
    print(status_txt, end="", flush=True)
    with log_file.open("a", encoding="utf-8") as lf:
        lf.write(status_txt)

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
    args = parser.parse_args()

    modo_resolvido = args.modo if args.modo is not None else ("bruto16x9" if args.fase == "coleta" else "5")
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
        "=========================================================================\n"
    )
    print(banner, end="", flush=True)
    with log_file.open("a", encoding="utf-8") as lf:
        lf.write(banner)

    try:
        if args.fase in ("coleta", "completa"):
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

            cmd_longo = [py, "curadoria_longos.py", "--limite", "1"]
            if args.simular:
                cmd_longo.append("--simular")
            _executar_etapa(
                "5.5/7 Curadoria e Renderização de Vídeo Longo 16:9",
                cmd_longo,
                log_file,
            )

        if args.fase in ("publicar", "completa"):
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

        cmd_limp = [py, "limpeza.py", "--ignorar-lock"]
        if args.simular:
            cmd_limp.append("--simular")
        _executar_etapa(
            "7/7 Limpeza de Disco (originais processados, cortes finalizados e temporários)",
            cmd_limp,
            log_file,
        )
    finally:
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


if __name__ == "__main__":
    main()
