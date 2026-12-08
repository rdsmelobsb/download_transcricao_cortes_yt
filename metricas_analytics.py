"""
Coleta de horas assistidas e inscritos ganhos via YouTube Analytics API v2.

Usa token separado (token_analytics.json) para nao invalidar o token.json
do pipeline de upload caso o escopo yt-analytics.readonly ainda nao tenha
sido autorizado pelo usuario.
"""

import argparse
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent
CLIENT_SECRETS_FILE = BASE_DIR / "client_secrets.json"
TOKEN_ANALYTICS_FILE = BASE_DIR / "token_analytics.json"
SCOPES_ANALYTICS = ["https://www.googleapis.com/auth/yt-analytics.readonly"]


def obter_servico_analytics(interativo: bool = False):
    if not interativo and not TOKEN_ANALYTICS_FILE.exists():
        return None
    try:
        import googleapiclient.discovery
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        creds = None
        if TOKEN_ANALYTICS_FILE.exists():
            creds = Credentials.from_authorized_user_file(str(TOKEN_ANALYTICS_FILE), SCOPES_ANALYTICS)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            elif interativo and CLIENT_SECRETS_FILE.exists():
                flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRETS_FILE), SCOPES_ANALYTICS)
                creds = flow.run_local_server(port=0)
            else:
                return None
            TOKEN_ANALYTICS_FILE.write_text(creds.to_json(), encoding="utf-8")
        return googleapiclient.discovery.build("youtubeAnalytics", "v2", credentials=creds)
    except Exception:
        return None


def consultar_analytics_videos(
    video_ids: list[str],
    dias: int = 28,
    analytics_service: Optional[Any] = None,
) -> dict[str, dict[str, Any]]:
    """
    Retorna {video_id: {"horas_assistidas": float, "inscritos_ganhos": int}}
    para os videos solicitados. Retorna {} se nao autorizado.
    """
    if not video_ids:
        return {}
    svc = analytics_service or obter_servico_analytics(interativo=False)
    if svc is None:
        return {}

    fim = datetime.utcnow().date()
    inicio = fim - timedelta(days=dias)
    resultados: dict[str, dict[str, Any]] = {}

    for i in range(0, len(video_ids), 200):
        lote = video_ids[i:i + 200]
        try:
            resp = svc.reports().query(
                ids="channel==MINE",
                startDate=inicio.isoformat(),
                endDate=fim.isoformat(),
                metrics="estimatedMinutesWatched,subscribersGained",
                dimensions="video",
                filters=f"video=={','.join(lote)}",
            ).execute()
            for row in resp.get("rows") or []:
                vid = str(row[0])
                minutos = float(row[1] or 0)
                inscritos = int(row[2] or 0)
                resultados[vid] = {
                    "horas_assistidas": round(minutos / 60.0, 2),
                    "inscritos_ganhos": inscritos,
                }
        except Exception:
            continue
    return resultados


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Autoriza e testa a YouTube Analytics API.")
    parser.add_argument("--autorizar", action="store_true", help="Abre navegador para autorizar yt-analytics.readonly.")
    args = parser.parse_args()
    if args.autorizar:
        svc = obter_servico_analytics(interativo=True)
        print("✅ YouTube Analytics autorizado com sucesso!" if svc else "❌ Falha na autorização.")
