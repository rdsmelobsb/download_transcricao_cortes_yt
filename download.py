import argparse
import json
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Optional
import yt_dlp

# =====================================================================
# 1. CONFIGURAÇÃO DE DIRETÓRIOS E ARQUIVOS
# =====================================================================

# Identifica a pasta exata onde este arquivo (download.py) está salvo
BASE_DIR = Path(__file__).resolve().parent

# Se o script já estiver dentro da pasta 'temp', usa a própria pasta.
# Caso contrário, cria/usa uma subpasta chamada 'temp'.
if BASE_DIR.name.lower() == "temp":
    TEMP_DIR = BASE_DIR
else:
    TEMP_DIR = BASE_DIR / "temp"
    TEMP_DIR.mkdir(parents=True, exist_ok=True)

# Define os caminhos padrão na mesma pasta do script
COOKIES_FILE = BASE_DIR / "cookies.txt"
CANAIS_FILE = BASE_DIR / "canais.json"
ARCHIVE_FILE = BASE_DIR / "historico_downloads.txt"


# =====================================================================
# 2. CONFIGURAÇÃO BASE E FILTROS DO YT-DLP
# =====================================================================

PALAVRAS_BLOQUEADAS_PADRAO: tuple[str, ...] = (
    "livro",
    "literatura",
    "poesia",
    "romance",
    "exposicao",
    "concerto",
    "cinema",
    "teatro",
    "musica",
    "orquestra",
    "coral",
    "melhores momentos",
    "copinha",
    "campeonato",
    "futebol",
    "brasileirao",
)

PALAVRAS_BLOQUEADAS_PLACAR_TV_BRASIL: tuple[str, ...] = (
    "x 0",
    "x 1",
    "x 2",
    "x 3",
)

PALAVRAS_BLOQUEADAS_INSTITUCIONAIS_CONGRESSO: tuple[str, ...] = (
    "eu e a lei",
    "entrevista dos vencedores",
    "vencedores",
    "premio",
    "premiacao",
    "plenarinho",
    "parlamento jovem",
    "camara mirim",
    "senado jovem",
    "videoaula",
    "concurso estudantil",
    "concurso escolar",
    "concurso literario",
    "concurso de redacao",
    "1o concurso",
    "2o concurso",
    "3o concurso",
    "4o concurso",
    "edicao do concurso",
    "festival",
)

PALAVRAS_BLOQUEADAS_LIFESTYLE_SAUDE: tuple[str, ...] = (
    "autocuidado",
    "cuida da sua saude",
    "bem-estar",
    "bem estar",
    "qualidade de vida",
    "vida saudavel",
    "habitos saudaveis",
    "dicas de saude",
    "saude emocional",
    "saude fisica e mental",
)

PALAVRAS_EXCECAO_LEGISLATIVA: tuple[str, ...] = (
    "pl",
    "pec",
    "mp",
    "projeto de lei",
    "aprova",
    "aprovado",
    "aprovada",
    "votacao",
    "vota",
    "senado aprova",
    "camara aprova",
    "congresso",
    "plenario",
    "comissao",
    "cpi",
    "sus",
    "anvisa",
    "orcamento",
    "lei",
    "verba",
    "recurso",
    "piso salarial",
)

_EXCECOES_PALAVRA_EXATA: set[str] = {"pl", "pec", "mp", "sus", "cpi", "lei", "vota", "anvisa"}

FORMATO_VIDEO_PADRAO: str = "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"

def _opcoes_base_ydl(output_template: str) -> dict:
    """Retorna as opções comuns do yt-dlp, incluindo autenticação via cookies."""
    ydl_opts = {
        "format": FORMATO_VIDEO_PADRAO,
        "merge_output_format": "mp4",
        "outtmpl": output_template,
        "quiet": False,
        "no_warnings": False,
        "js_runtimes": {"deno": {"path": None}, "node": {"path": None}},
        "remote_components": ["ejs:github"],
        "http_headers": {"Accept-Language": "pt-BR,pt;q=0.9"},
        "extractor_args": {
            "youtube": {"lang": ["pt"]},
            "youtubetab": {"skip": ["authcheck"]},
        },
    }

    if COOKIES_FILE.exists():
        ydl_opts["cookiefile"] = str(COOKIES_FILE)
        print(f"-> Usando cookies de autenticação em: {COOKIES_FILE.name}")
    else:
        print(f"-> Aviso: '{COOKIES_FILE.name}' não encontrado em {BASE_DIR}.")
        print("-> Tentando baixar sem cookies...")

    return ydl_opts


def _normalizar_texto(texto: str) -> str:
    """Remove acentos e converte para minúsculas para comparação editorial segura."""
    sem_acento = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode("ascii")
    return sem_acento.lower().strip()


def _termo_casa_titulo(termo_norm: str, titulo_norm: str) -> bool:
    """Verifica se termo aparece no título iniciando uma palavra (evita falso positivo de substring)."""
    if not termo_norm or not titulo_norm:
        return False
    sufixo = r"(?!\w)" if termo_norm[-1].isdigit() else ""
    return bool(re.search(rf"(?<!\w){re.escape(termo_norm)}{sufixo}", titulo_norm))


def _termo_excecao_casa_titulo(termo_norm: str, titulo_norm: str) -> bool:
    """Verifica se termo de exceção aparece no título, exigindo palavra inteira para siglas curtas."""
    if not termo_norm or not titulo_norm:
        return False
    if termo_norm in _EXCECOES_PALAVRA_EXATA:
        return bool(re.search(rf"(?<!\w){re.escape(termo_norm)}(?!\w)", titulo_norm))
    return _termo_casa_titulo(termo_norm, titulo_norm)


def _deduplicar_termos(termos: list) -> list[str]:
    """Normaliza e remove duplicatas preservando a primeira grafia de cada termo."""
    combinadas: list[str] = []
    vistos: set[str] = set()
    for termo in termos:
        if not termo or not str(termo).strip():
            continue
        norm = _normalizar_texto(str(termo))
        if norm and norm not in vistos:
            vistos.add(norm)
            combinadas.append(str(termo).strip())
    return combinadas


def combinar_palavras_bloqueadas(canal: dict) -> list[str]:
    """Combina a blacklist padrão com os termos específicos do canal sem duplicatas."""
    usar_padrao = canal.get("usar_bloqueios_padrao", True)
    base = list(PALAVRAS_BLOQUEADAS_PADRAO) if usar_padrao else []
    eh_tv_brasil = (
        _normalizar_texto(str(canal.get("nome") or "")) == "tv brasil"
        or "@tvbrasil" in str(canal.get("url") or "").lower()
    )
    if usar_padrao and eh_tv_brasil:
        base.extend(PALAVRAS_BLOQUEADAS_PLACAR_TV_BRASIL)
    nome_norm = _normalizar_texto(str(canal.get("nome") or ""))
    url_lower = str(canal.get("url") or "").lower()
    eh_congresso = (
        nome_norm in {"camara dos deputados", "senado federal"}
        or "@camaradosdeputadosoficial" in url_lower
        or "@tvsenado" in url_lower
    )
    if usar_padrao and eh_congresso:
        base.extend(PALAVRAS_BLOQUEADAS_INSTITUCIONAIS_CONGRESSO)
    especificas = canal.get("palavras_bloqueadas") or []
    return _deduplicar_termos([*base, *especificas])


def combinar_palavras_bloqueadas_lifestyle(canal: dict) -> list[str]:
    """Combina os termos padrão de lifestyle/saúde com os específicos do canal sem duplicatas."""
    usar_padrao = canal.get("usar_bloqueios_padrao", True)
    base = list(PALAVRAS_BLOQUEADAS_LIFESTYLE_SAUDE) if usar_padrao else []
    especificas = canal.get("palavras_bloqueadas_lifestyle") or []
    return _deduplicar_termos([*base, *especificas])


def criar_filtro_video(
    duracao_min: Optional[int] = None,
    duracao_max: Optional[int] = None,
    palavras_bloqueadas: Optional[list[str]] = None,
    palavras_obrigatorias: Optional[list[str]] = None,
    palavras_bloqueadas_condicionais: Optional[list[str]] = None,
    palavras_excecao_condicional: Optional[list[str]] = None,
):
    """
    Cria uma função match_filter para o yt-dlp ignorar lives, filtrar por duração
    e barrar vídeos fora da linha editorial (blacklist/whitelist no título) antes do download.
    """
    bloqueadas_norm = [_normalizar_texto(p) for p in (palavras_bloqueadas or []) if p and p.strip()]
    obrigatorias_norm = [_normalizar_texto(p) for p in (palavras_obrigatorias or []) if p and p.strip()]
    condicionais_norm = [
        _normalizar_texto(p) for p in (palavras_bloqueadas_condicionais or []) if p and str(p).strip()
    ]
    excecoes_raw = (
        PALAVRAS_EXCECAO_LEGISLATIVA
        if palavras_excecao_condicional is None
        else palavras_excecao_condicional
    )
    excecoes_norm = [_normalizar_texto(p) for p in excecoes_raw if p and str(p).strip()]

    def _filtro(info: dict, *, incomplete: bool) -> Optional[str]:
        if incomplete:
            return None

        if info.get("is_live") or info.get("live_status") == "is_live":
            return "Ignorado: transmissão ao vivo em andamento."

        duracao = info.get("duration")
        if duracao is not None:
            if duracao_min is not None and duracao < duracao_min:
                return f"Ignorado: duração ({duracao}s) menor que o mínimo ({duracao_min}s)."
            if duracao_max is not None and duracao > duracao_max:
                return f"Ignorado: duração ({duracao}s) maior que o máximo ({duracao_max}s)."

        titulo_norm = _normalizar_texto(info.get("title") or "")
        if titulo_norm:
            for termo in bloqueadas_norm:
                if _termo_casa_titulo(termo, titulo_norm):
                    return f"Ignorado (filtro editorial — bloqueado '{termo}'): {info.get('title')}"

            for termo in condicionais_norm:
                if _termo_casa_titulo(termo, titulo_norm) and not any(
                    _termo_excecao_casa_titulo(exc, titulo_norm) for exc in excecoes_norm
                ):
                    return f"Ignorado (filtro editorial lifestyle — bloqueado '{termo}'): {info.get('title')}"

            if obrigatorias_norm and not any(_termo_casa_titulo(termo, titulo_norm) for termo in obrigatorias_norm):
                return f"Ignorado (filtro editorial — fora do nicho): {info.get('title')}"

        return None

    return _filtro


# =====================================================================
# 3. FUNÇÃO DE DOWNLOAD MANUAL (VÍDEO ÚNICO)
# =====================================================================

def download_youtube_video(youtube_url: str, job_id: str) -> Path:
    """
    Baixa um vídeo do YouTube na melhor qualidade disponível e salva em MP4.

    Parâmetros:
        youtube_url (str): O link completo do vídeo do YouTube.
        job_id (str): Um código único para dar nome ao arquivo baixado.

    Retorna:
        Path: O caminho completo do arquivo de vídeo salvo no computador.
    """
    output_template = str(TEMP_DIR / f"{job_id}_raw.%(ext)s")
    ydl_opts = _opcoes_base_ydl(output_template)
    ydl_opts["noplaylist"] = True

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.extract_info(youtube_url, download=True)

    final_path = TEMP_DIR / f"{job_id}_raw.mp4"

    if not final_path.exists():
        arquivos_encontrados = list(TEMP_DIR.glob(f"{job_id}_raw.*"))
        if arquivos_encontrados:
            final_path = arquivos_encontrados[0]
        else:
            raise FileNotFoundError(
                f"Falha ao localizar o vídeo baixado na pasta: {TEMP_DIR}"
            )

    return final_path


# =====================================================================
# 4. MONITORAMENTO AUTOMÁTICO DE CANAIS (VIA CANAIS.JSON)
# =====================================================================

def monitorar_canais(config_path: Path = CANAIS_FILE, dry_run: bool = False) -> None:
    """Lê a lista de canais do JSON e baixa apenas os vídeos novos dentro dos filtros."""
    if not config_path.exists():
        print(f"❌ Arquivo de configuração não encontrado: {config_path}")
        return

    with config_path.open("r", encoding="utf-8") as f:
        canais = json.load(f)

    if not isinstance(canais, list):
        print(f"❌ O arquivo '{config_path.name}' deve conter uma lista JSON de canais.")
        return

    canais_ativos = [c for c in canais if c.get("ativo", True)]
    if not canais_ativos:
        print(f"⚠️ Nenhum canal ativo encontrado em '{config_path.name}'.")
        print("-> Edite o arquivo e defina \"ativo\": true nos canais que deseja monitorar.")
        return

    print(f"🔎 Iniciando verificação de {len(canais_ativos)} canal(is)...")
    if dry_run:
        print("🧪 Modo simulação (--dry-run): nenhum vídeo será baixado.\n")

    for canal in canais_ativos:
        nome = canal.get("nome") or canal.get("url", "Canal sem nome")
        url = (canal.get("url") or "").strip()
        if not url:
            print(f"⚠️ Canal '{nome}' sem URL configurada. Pulando...")
            continue

        max_recentes = int(canal.get("max_recentes", 3))
        duracao_min = canal.get("duracao_min_segundos")
        duracao_max = canal.get("duracao_max_segundos")
        palavras_bloqueadas = combinar_palavras_bloqueadas(canal)
        palavras_obrigatorias = canal.get("palavras_obrigatorias") or []
        palavras_bloqueadas_condicionais = combinar_palavras_bloqueadas_lifestyle(canal)
        palavras_excecao_condicional = canal.get("palavras_excecao_legislativa")

        print(f"\n=== Verificando: {nome} (últimos {max_recentes} vídeos) ===")

        output_template = str(
            TEMP_DIR / "%(upload_date)s_%(id)s_%(title).60B.%(ext)s"
        )
        ydl_opts = _opcoes_base_ydl(output_template)
        ydl_opts.update({
            "noplaylist": False,
            "playlistend": max_recentes,
            "ignoreerrors": True,
            "restrictfilenames": True,
            "download_archive": str(ARCHIVE_FILE),
            "match_filter": criar_filtro_video(
                duracao_min,
                duracao_max,
                palavras_bloqueadas=palavras_bloqueadas,
                palavras_obrigatorias=palavras_obrigatorias,
                palavras_bloqueadas_condicionais=palavras_bloqueadas_condicionais,
                palavras_excecao_condicional=palavras_excecao_condicional,
            ),
        })

        if dry_run:
            ydl_opts["simulate"] = True

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
        except Exception as e:
            print(f"❌ Erro ao verificar o canal '{nome}': {e}")

    print("\n🏁 Verificação de canais concluída!")


# =====================================================================
# 5. PONTO DE PARTIDA DO PROGRAMA
# =====================================================================

def executar_modo_manual() -> None:
    print("--- BAIXADOR DE VÍDEOS DO YOUTUBE ---")
    url_input = input("Digite o link do vídeo do YouTube: ").strip()

    if not url_input:
        print("Erro: Nenhum link foi fornecido.")
        return

    unique_job_id = str(uuid.uuid4())[:8]
    print(f"\nIniciando download (ID: {unique_job_id})...")
    print(f"Pasta de destino: {TEMP_DIR}\n")

    try:
        video_path = download_youtube_video(url_input, unique_job_id)
        print("\n✅ Download concluído com sucesso!")
        print(f"📁 Arquivo salvo em: {video_path}")
    except Exception as e:
        print(f"\n❌ Ocorreu um erro no download: {e}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Baixador de vídeos do YouTube (modo manual ou monitor de canais)."
    )
    parser.add_argument(
        "--monitor",
        action="store_true",
        help="Verifica automaticamente os canais listados em canais.json.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=CANAIS_FILE,
        help="Caminho para o arquivo JSON de canais (padrão: canais.json).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula a verificação sem baixar os vídeos nem gravar no histórico.",
    )

    args = parser.parse_args()

    if args.monitor:
        monitorar_canais(config_path=args.config, dry_run=args.dry_run)
    else:
        executar_modo_manual()
