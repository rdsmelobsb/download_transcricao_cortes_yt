"""
Curadoria e Renderização Automática de Vídeos Longos (16:9) — Canal Política Direta.

Seleciona o vídeo fonte mais quente/recente com >= 10 minutos em temp/ que ainda
não possui um vídeo longo gerado no manifesto, pede ao Gemini o melhor bloco
contínuo de 8 a 15 minutos com metadados de SEO e narração, renderiza em 16:9
com vinhetas (render_longo.py), gera a thumbnail (gerar_thumbnail_longo.py) e
registra no manifesto com tipo="longo".
"""

import argparse
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import google.generativeai as genai
from dotenv import load_dotenv

import gerar_thumbnail_longo
import manifesto
import render_longo

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
ENV_FILE = BASE_DIR / ".env"


def _duracao_video_segundos(video_path: Path) -> float:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(video_path),
            ],
            text=True,
        ).strip()
        return float(out)
    except Exception:
        return 0.0


def _extrair_video_id(nome_arquivo: str) -> str:
    m = re.match(r"^\d{8}_([A-Za-z0-9_-]{11})_", nome_arquivo)
    return m.group(1) if m else Path(nome_arquivo).stem[:16]


def _resumir_srt_para_gemini(srt_path: Path, max_chars: int = 28000) -> str:
    """Lê o SRT e compacta timestamps + texto para caber com folga no prompt."""
    linhas_out = []
    blocos = srt_path.read_text(encoding="utf-8", errors="ignore").split("\n\n")
    for b in blocos:
        partes = [p.strip() for p in b.strip().splitlines() if p.strip()]
        if len(partes) >= 3 and "-->" in partes[1]:
            ts_ini = partes[1].split("-->")[0].strip().split(",")[0]
            texto = " ".join(partes[2:])
            linhas_out.append(f"[{ts_ini}] {texto}")
    conteudo = "\n".join(linhas_out)
    if len(conteudo) > max_chars:
        conteudo = conteudo[:max_chars] + "\n...[transcrição truncada]..."
    return conteudo


def _hhmmss_para_seg(ts: str) -> float:
    partes = ts.strip().split(":")
    if len(partes) == 3:
        return int(partes[0]) * 3600 + int(partes[1]) * 60 + float(partes[2].replace(",", "."))
    if len(partes) == 2:
        return int(partes[0]) * 60 + float(partes[1].replace(",", "."))
    return float(ts)


def curar_e_renderizar_longo(limite: int = 1, simular: bool = False) -> int:
    load_dotenv(ENV_FILE)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("❌ GEMINI_API_KEY não configurada no .env.")
        return 0
    genai.configure(api_key=api_key)

    tarefas = manifesto.carregar()
    videos_com_longo = {
        t.get("video_path") for t in tarefas if t.get("tipo") == "longo"
    }

    candidatos = sorted(
        [
            p for p in TEMP_DIR.glob("*.mp4")
            if not p.name.startswith(("corte_", "gancho_", "conteudo_", "cartela_", "norm_", "yt_upload_"))
            and p.name not in videos_com_longo
            and p.with_suffix(".srt").exists()
        ],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )

    gerados = 0
    for video_path in candidatos:
        if gerados >= limite:
            break
        dur_total = _duracao_video_segundos(video_path)
        if dur_total < 600:  # Precisa de pelo menos 10 min para gerar um longo de 8-15 min
            continue

        srt_path = video_path.with_suffix(".srt")
        vid_id = _extrair_video_id(video_path.name)
        print(f"🔎 Analisando candidato a vídeo longo: {video_path.name} ({int(dur_total/60)} min)")

        srt_resumo = _resumir_srt_para_gemini(srt_path)
        prompt = f"""
Você é o editor-chefe do canal Política Direta (YouTube 16:9).
Analise a transcrição abaixo do vídeo '{video_path.name}' (duração total {int(dur_total)}s) e escolha O MELHOR bloco contínuo de **8 a 15 minutos** (entre 480s e 900s) sobre política nacional, economia real ou declarações fortes.

Retorne APENAS um JSON válido (sem markdown) com estas chaves exatas:
- "start_hhmmss": string "HH:MM:SS" do início do bloco
- "end_hhmmss": string "HH:MM:SS" do fim do bloco
- "title": título SEO para YouTube (máx 70 caracteres, PT-BR)
- "titulo_capa": frase curta de impacto para capa
- "texto_narracao_intro": texto curto (2 frases, máx 35 palavras) para locutor narrar na abertura contextualizando o vídeo
- "titulo_cartela_l1": título curto em CAIXA ALTA para a cartela (máx 4 palavras)
- "titulo_cartela_l2": subtítulo para a cartela (máx 8 palavras)
- "selo_destaque": selo curto da thumbnail (ex: "AO VIVO", "URGENTE", "EXCLUSIVO")
- "linha_principal": 2-3 palavras em CAIXA ALTA para thumbnail
- "linha_secundaria": frase curta de impacto entre aspas para thumbnail
- "texto_publicacao": descrição em 3 parágrafos curtos com resumo e pergunta para comentários
- "hashtags": string com 5 hashtags começando com #PolíticaDireta

TRANSCRIÇÃO:
{srt_resumo}
"""
        try:
            model = genai.GenerativeModel("gemini-2.5-flash")
            resp = model.generate_content(prompt)
            raw = resp.text.strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
            dados = json.loads(raw)

            ini_s = _hhmmss_para_seg(dados["start_hhmmss"])
            fim_s = _hhmmss_para_seg(dados["end_hhmmss"])
            if fim_s - ini_s < 420 or fim_s > dur_total:
                print(f"⚠️ Intervalo inválido ({ini_s}s -> {fim_s}s). Pulando...")
                continue

            if simular:
                print(f"🧪 [SIMULAÇÃO] Longo planejado: {dados['title']} ({int((fim_s-ini_s)/60)} min)")
                gerados += 1
                continue

            nome_id = f"{vid_id}_auto"
            video_out = render_longo.renderizar_video_longo(
                video_fonte=video_path,
                inicio_seg=ini_s,
                fim_seg=fim_s,
                nome_identificador=nome_id,
                texto_narracao_intro=dados["texto_narracao_intro"],
                titulo_cartela_l1=dados["titulo_cartela_l1"],
                titulo_cartela_l2=dados["titulo_cartela_l2"],
            )

            thumb_out = OUTPUT_DIR / f"thumb_longo_{nome_id}.jpg"
            gerar_thumbnail_longo.gerar_thumbnail_longo(
                video_path=video_path,
                timestamp_frame=min(ini_s + 20.0, fim_s - 5.0),
                selo_destaque=dados["selo_destaque"],
                linha_principal=dados["linha_principal"],
                linha_secundaria=dados["linha_secundaria"],
                output_thumb_path=thumb_out,
            )

            nova_tarefa: dict[str, Any] = {
                "id": f"longo_{vid_id}_1",
                "tipo": "longo",
                "ordem": 1,
                "horario_sugerido": "19:30",
                "nome": re.sub(r"[^A-Za-z0-9 ]", "", dados["title"])[:45].strip(),
                "video_path": video_path.name,
                "title": dados["title"],
                "start": ini_s,
                "end": fim_s,
                "titulo_capa": dados["titulo_capa"],
                "texto_publicacao": dados["texto_publicacao"],
                "hashtags": dados["hashtags"],
                "status": manifesto.STATUS_RENDERIZADO,
                "arquivo_final": f"cortes_prontos/{video_out.name}",
                "thumbnail_path": f"cortes_prontos/{thumb_out.name}",
                "modo": "16x9_longo",
                "nota_afinidade": 95,
                "categoria_editorial": "POLITICA_BRASILIA",
                "criado_em": datetime.now().isoformat(timespec="seconds"),
            }
            tarefas_atuais = manifesto.carregar()
            tarefas_atuais.append(nova_tarefa)
            manifesto.salvar(tarefas_atuais)
            print(f"✅ Longo [{nova_tarefa['id']}] salvo no manifesto!")
            gerados += 1
        except Exception as e:
            print(f"⚠️ Erro ao processar longo de {video_path.name}: {e}")

    return gerados


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Curadoria e renderização automática de vídeos longos.")
    parser.add_argument("--limite", type=int, default=1, help="Máximo de vídeos longos para gerar por execução.")
    parser.add_argument("--simular", action="store_true", help="Apenas simula a curadoria sem renderizar.")
    args = parser.parse_args()
    curar_e_renderizar_longo(limite=args.limite, simular=args.simular)
