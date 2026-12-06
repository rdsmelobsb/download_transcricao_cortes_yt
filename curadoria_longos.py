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

from dotenv import load_dotenv
from google import genai
from google.genai import types

import gerar_thumbnail_longo
import manifesto
import otimizador_youtube_ptbr
import render_longo
import validador_packaging

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "cortes_prontos"
ENV_FILE = BASE_DIR / ".env"
MODELO_GEMINI_PADRAO = "gemini-2.5-flash"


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


def selecionar_metadados_longo(dados_gemini: dict[str, Any]) -> dict[str, Any]:
    """
    Consolida embalagem vencedora (yt-package), narração vencedora (yt-script PT-BR),
    SEO validado (yt-seo) e capítulos brutos, com fallback total para JSON legado.
    """
    opcoes_pack = dados_gemini.get("opcoes_packaging")
    if not isinstance(opcoes_pack, list) or not opcoes_pack:
        opcoes_pack = [
            {
                "title": str(dados_gemini.get("title") or "Vídeo Política Direta").strip(),
                "selo_destaque": str(dados_gemini.get("selo_destaque") or "URGENTE").strip(),
                "linha_principal": str(dados_gemini.get("linha_principal") or "POLÍTICA DIRETA").strip(),
                "linha_secundaria": str(dados_gemini.get("linha_secundaria") or "VEJA OS DETALHES").strip(),
                "titulo_capa": str(dados_gemini.get("titulo_capa") or "").strip(),
            }
        ]
    pack_vencedor, pack_aval = validador_packaging.selecionar_melhor_packaging_longo(opcoes_pack)

    opcoes_narr = dados_gemini.get("opcoes_narracao_intro")
    if isinstance(opcoes_narr, list) and opcoes_narr:
        narr_vencedora, narr_aval = otimizador_youtube_ptbr.selecionar_melhor_narracao_ptbr(opcoes_narr)
    else:
        narr_vencedora, narr_aval = otimizador_youtube_ptbr.selecionar_melhor_narracao_ptbr(
            [str(dados_gemini.get("texto_narracao_intro") or "").strip()]
        )

    texto_pub = str(dados_gemini.get("texto_publicacao") or "").strip()
    resumo_topo = str(dados_gemini.get("resumo_topo_seo") or "").strip()
    if not resumo_topo and texto_pub:
        resumo_topo = texto_pub.split("\n\n")[0].strip()[:200]

    queries_raw = dados_gemini.get("queries_busca") or []
    if isinstance(queries_raw, str):
        queries_busca = [q.strip() for q in queries_raw.split(",") if q.strip()][:3]
    elif isinstance(queries_raw, list):
        queries_busca = [str(q).strip() for q in queries_raw if str(q).strip()][:3]
    else:
        queries_busca = []

    title_final = str(pack_vencedor.get("title") or dados_gemini.get("title") or "").strip()
    seo_res = otimizador_youtube_ptbr.validar_seo_youtube(
        title=title_final,
        descricao_topo=resumo_topo,
        queries_busca=queries_busca,
        tags_seo=dados_gemini.get("tags_seo"),
        eh_longo=True,
    )

    capitulos_brutos = dados_gemini.get("capitulos")
    if not isinstance(capitulos_brutos, list):
        capitulos_brutos = []

    return {
        "title": title_final,
        "titulo_capa": str(pack_vencedor.get("titulo_capa") or dados_gemini.get("titulo_capa") or "").strip(),
        "selo_destaque": str(pack_vencedor.get("selo_destaque") or dados_gemini.get("selo_destaque") or "URGENTE").strip(),
        "linha_principal": str(pack_vencedor.get("linha_principal") or dados_gemini.get("linha_principal") or "").strip(),
        "linha_secundaria": str(pack_vencedor.get("linha_secundaria") or dados_gemini.get("linha_secundaria") or "").strip(),
        "packaging_score": int(pack_aval["score"]),
        "texto_narracao_intro": narr_vencedora,
        "hook_score": int(narr_aval["score"]),
        "titulo_cartela_l1": str(dados_gemini.get("titulo_cartela_l1") or "POLÍTICA DIRETA").strip(),
        "titulo_cartela_l2": str(dados_gemini.get("titulo_cartela_l2") or "").strip(),
        "resumo_topo_seo": resumo_topo,
        "queries_busca": queries_busca,
        "tags_seo": seo_res["tags_limpas"],
        "seo_score": int(seo_res["score"]),
        "capitulos_brutos": capitulos_brutos,
        "texto_publicacao": texto_pub,
        "hashtags": str(dados_gemini.get("hashtags") or "#PolíticaDireta #Notícias").strip(),
    }


def curar_e_renderizar_longo(limite: int = 1, simular: bool = False) -> int:
    load_dotenv(ENV_FILE)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("❌ GEMINI_API_KEY não configurada no .env.")
        return 0

    tarefas = manifesto.carregar()
    videos_com_longo = {
        t.get("video_path") for t in tarefas if t.get("tipo") == "longo"
    }

    originais_com_srt = sorted(
        [
            p for p in TEMP_DIR.glob("*.mp4")
            if not p.name.startswith(("corte_", "gancho_", "conteudo_", "cartela_", "norm_", "yt_upload_"))
            and p.with_suffix(".srt").exists()
        ],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    candidatos = [p for p in originais_com_srt if p.name not in videos_com_longo]
    ja_com_longo = len(originais_com_srt) - len(candidatos)

    print(
        f"🎞️  Curadoria de longos: {len(candidatos)} candidato(s) pendente(s) com .srt em temp/ "
        f"(já possuem longo: {ja_com_longo})."
    )
    if not candidatos:
        print(
            "ℹ️  Curadoria de longos: nenhum vídeo original elegível encontrado em temp/ "
            "(sem .mp4+.srt pendentes ou todos já possuem vídeo longo)."
        )
        return 0

    client = genai.Client(api_key=api_key)
    gerados = 0
    avaliados = 0
    pulados_duracao = 0
    for video_path in candidatos:
        if gerados >= limite:
            break
        dur_total = _duracao_video_segundos(video_path)
        if dur_total < 600:  # Precisa de pelo menos 10 min para gerar um longo de 8-15 min
            pulados_duracao += 1
            print(
                f"⏭️  Pulando '{video_path.name}': duração ({int(dur_total)}s / {dur_total/60:.1f} min) "
                "inferior ao mínimo de 10 min (600s)."
            )
            continue

        avaliados += 1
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
- "opcoes_packaging": array com 3 variações complementares de embalagem, cada uma com:
  - "title": título SEO para YouTube (máx 60 chars ideal, máx 90, PT-BR, com dado concreto ou pergunta)
  - "selo_destaque": selo curto da thumbnail (ex: "AO VIVO", "URGENTE", "EXCLUSIVO")
  - "linha_principal": 2-3 palavras em CAIXA ALTA para thumbnail (SEM repetir palavras do title)
  - "linha_secundaria": frase curta de impacto entre aspas (máx 4 palavras, SEM repetir o title)
  - "titulo_capa": frase curta de impacto para capa
- "opcoes_narracao_intro": array com 3 opções de gancho jornalístico PT-BR (18 a 35 palavras cada) com dado concreto/impacto no cidadão. PROIBIDO começar com "Olá", "Oi", "Seja bem-vindo" ou "Você está no Política Direta"
- "titulo_cartela_l1": título curto em CAIXA ALTA para a cartela (máx 4 palavras)
- "titulo_cartela_l2": subtítulo para a cartela (máx 8 palavras)
- "resumo_topo_seo": 1 a 2 frases curtas (máx 200 chars) para as 2 primeiras linhas acima do "...mais", contendo os termos de "queries_busca"
- "queries_busca": array com 3 buscas reais que um brasileiro digitaria no YouTube
- "tags_seo": array com 12 a 15 tags curtas de desambiguação (nomes próprios, cargos, siglas, leis — SEM #)
- "capitulos": array com 4 a 6 marcos cronológicos dentro do bloco escolhido, cada um com {{"timestamp_hhmmss": "HH:MM:SS", "titulo": "3 a 5 palavras"}}
- "texto_publicacao": descrição em 3 parágrafos curtos com resumo e pergunta para comentários
- "hashtags": string com 5 hashtags começando com #PolíticaDireta

TRANSCRIÇÃO:
{srt_resumo}
"""
        try:
            print(f"🤖 Consultando Gemini ({MODELO_GEMINI_PADRAO} via google.genai) para '{video_path.name}'...")
            resp = client.models.generate_content(
                model=MODELO_GEMINI_PADRAO,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.3,
                    response_mime_type="application/json",
                ),
            )
            raw = (resp.text or "").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
            dados = json.loads(raw)

            ini_s = _hhmmss_para_seg(dados["start_hhmmss"])
            fim_s = _hhmmss_para_seg(dados["end_hhmmss"])
            if fim_s - ini_s < 420 or fim_s > dur_total:
                print(f"⚠️ Intervalo inválido ({ini_s}s -> {fim_s}s). Pulando...")
                continue

            meta = selecionar_metadados_longo(dados)

            if simular:
                cap_sim = otimizador_youtube_ptbr.construir_e_validar_capitulos(
                    meta["capitulos_brutos"],
                    inicio_bloco_seg=ini_s,
                    duracao_total_video_seg=(fim_s - ini_s) + 26.0,
                    offset_abertura_seg=26.0,
                )
                print(
                    f"🧪 [SIMULAÇÃO] Longo planejado: {meta['title']} ({int((fim_s-ini_s)/60)} min) "
                    f"| Pack: {meta['packaging_score']} | Hook: {meta['hook_score']} | SEO: {meta['seo_score']} "
                    f"| Capítulos: {len(cap_sim['capitulos'])}"
                )
                gerados += 1
                continue

            nome_id = f"{vid_id}_auto"
            render_res = render_longo.renderizar_video_longo_com_metadados(
                video_fonte=video_path,
                inicio_seg=ini_s,
                fim_seg=fim_s,
                nome_identificador=nome_id,
                texto_narracao_intro=meta["texto_narracao_intro"],
                titulo_cartela_l1=meta["titulo_cartela_l1"],
                titulo_cartela_l2=meta["titulo_cartela_l2"],
            )
            video_out = render_res["video_path"]
            cap_res = otimizador_youtube_ptbr.construir_e_validar_capitulos(
                meta["capitulos_brutos"],
                inicio_bloco_seg=ini_s,
                duracao_total_video_seg=render_res["duracao_total_seg"],
                offset_abertura_seg=render_res["offset_conteudo_seg"],
            )

            thumb_out = OUTPUT_DIR / f"thumb_longo_{nome_id}.jpg"
            gerar_thumbnail_longo.gerar_thumbnail_longo(
                video_path=video_path,
                timestamp_frame=min(ini_s + 20.0, fim_s - 5.0),
                selo_destaque=meta["selo_destaque"],
                linha_principal=meta["linha_principal"],
                linha_secundaria=meta["linha_secundaria"],
                output_thumb_path=thumb_out,
            )

            nova_tarefa: dict[str, Any] = {
                "id": f"longo_{vid_id}_1",
                "tipo": "longo",
                "ordem": 1,
                "horario_sugerido": "19:30",
                "nome": re.sub(r"[^A-Za-z0-9 ]", "", meta["title"])[:45].strip(),
                "video_path": video_path.name,
                "title": meta["title"],
                "start": ini_s,
                "end": fim_s,
                "titulo_capa": meta["titulo_capa"],
                "texto_publicacao": meta["texto_publicacao"],
                "hashtags": meta["hashtags"],
                "resumo_topo_seo": meta["resumo_topo_seo"],
                "queries_busca": meta["queries_busca"],
                "tags_seo": meta["tags_seo"],
                "seo_score": meta["seo_score"],
                "packaging_score": meta["packaging_score"],
                "hook_score": meta["hook_score"],
                "capitulos_texto": cap_res["bloco_texto"],
                "capitulos_validos": cap_res["valido"],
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
            print(f"⚠️ Erro ao processar longo de {video_path.name}: {type(e).__name__}: {e}")

    print(
        f"🏁 Curadoria de longos concluída: {gerados} vídeo(s) longo(s) gerado(s) "
        f"(avaliados: {avaliados}, pulados por duração <10m: {pulados_duracao})."
    )
    return gerados


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Curadoria e renderização automática de vídeos longos.")
    parser.add_argument("--limite", type=int, default=1, help="Máximo de vídeos longos para gerar por execução.")
    parser.add_argument("--simular", action="store_true", help="Apenas simula a curadoria sem renderizar.")
    args = parser.parse_args()
    curar_e_renderizar_longo(limite=args.limite, simular=args.simular)
