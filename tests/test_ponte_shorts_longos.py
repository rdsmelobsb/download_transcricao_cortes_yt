import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import manifesto
import ponte_shorts_longos as psl


def _agora():
    return datetime(2026, 12, 8, 12, 0, 0)


def _short(sid, views, cat="POLITICA_BRASILIA", vp="20261206_PYQz0d1BOho_v.mp4", dias=2, tags=None):
    dt = (_agora() - timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": sid,
        "tipo": "corte",
        "status": "publicado",
        "youtube_video_id": f"yt_{sid}",
        "video_path": vp,
        "title": f"Short {sid}",
        "categoria_editorial": cat,
        "agendado_para_utc": dt,
        "metricas_yt": {"views": views},
        "tags_seo": tags or ["lula", "reforma", "agraria"],
        "queries_busca": [],
    }


def _longo(lid, vp="20261206_PYQz0d1BOho_v.mp4", cat="POLITICA_BRASILIA", dias=2, futuro=False, tags=None):
    delta = timedelta(days=1) if futuro else -timedelta(days=dias)
    dt = (_agora() + delta).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": lid,
        "tipo": "longo",
        "status": "publicado",
        "youtube_video_id": f"yt_{lid}",
        "video_path": vp,
        "title": f"Longo {lid}",
        "categoria_editorial": cat,
        "agendado_para_utc": dt,
        "metricas_yt": {"views": 1},
        "tags_seo": tags or ["lula", "reforma", "agraria"],
        "queries_busca": [],
    }


def test_selecionar_shorts_quentes_top_10_porcento():
    agora = _agora()
    shorts = [_short(f"s{i}", views=100 + i * 100) for i in range(10)]
    shorts.append(_short("fora", views=9999, cat="FORA_DO_NICHO"))
    shorts.append(_short("antigo", views=9999, dias=15))
    quentes = psl.selecionar_shorts_quentes(shorts, agora=agora)
    assert [q["id"] for q in quentes] == ["s9"]


def test_encontrar_longo_relacionado_prioriza_irmao_direto_e_ignora_futuro():
    agora = _agora()
    s = _short("s1", 1000)
    l_fut = _longo("lf", futuro=True)
    l_dir = _longo("ld", futuro=False)
    l_tem = _longo("lt", vp="20261206_OUTRO123456_v.mp4", tags=["lula", "reforma", "congresso"])
    assert psl.encontrar_longo_relacionado(s, [l_fut], agora=agora) is None
    res = psl.encontrar_longo_relacionado(s, [l_fut, l_tem, l_dir], agora=agora)
    assert res["tipo_casamento"] == "irmao_direto"
    assert res["longo"]["id"] == "ld"


def test_encontrar_longo_relacionado_tematico_jaccard():
    agora = _agora()
    s = _short("s1", 1000, vp="20261206_AAAAAAAAAAA_v.mp4", tags=["inss", "aposentadoria", "salario"])
    l_ok = _longo("l1", vp="20261206_BBBBBBBBBBB_v.mp4", tags=["inss", "aposentadoria", "beneficio"])
    l_longe = _longo("l2", vp="20261206_CCCCCCCCCCC_v.mp4", tags=["petrobras", "dolar", "juros"])
    assert psl.encontrar_longo_relacionado(s, [l_longe], agora=agora) is None
    res = psl.encontrar_longo_relacionado(s, [l_longe, l_ok], agora=agora)
    assert res["tipo_casamento"] == "irmao_tematico"
    assert res["longo"]["id"] == "l1"


def test_montar_descricao_com_ponte_idempotente_e_limite():
    d1 = psl.montar_descricao_com_ponte("Texto original", "https://youtu.be/abc", "Titulo Longo")
    assert d1.startswith(psl.MARCADOR_LINK)
    d2 = psl.montar_descricao_com_ponte(d1, "https://youtu.be/xyz", "Novo Titulo")
    assert d2.count(psl.MARCADOR_LINK) == 1
    assert "https://youtu.be/xyz" in d2
    d_longa = psl.montar_descricao_com_ponte("A" * 6000, "https://youtu.be/xyz", "Titulo")
    assert len(d_longa) <= psl.MAX_CHAR_DESCRICAO


def test_calcular_demanda_longos():
    agora = _agora()
    s1 = _short("s1", 1500, vp="20261206_AAAAAAAAAAA_v.mp4")
    s2 = _short("s2", 800, vp="20261206_BBBBBBBBBBB_v.mp4")
    l1 = _longo("l1", vp="20261206_AAAAAAAAAAA_v.mp4")
    dem = psl.calcular_demanda_longos([s1, s2, l1], agora=agora)
    assert len(dem) == 0 or all(d["chave_video"] != "20261206_AAAAAAAAAAA_v" for d in dem)


def test_aplicar_pontes_simular_nao_chama_api():
    agora = _agora()
    yt = MagicMock()
    s = _short("s1", 1000)
    l = _longo("l1")
    res = psl.aplicar_pontes(yt, [s, l], max_ops=3, simular=True, agora=agora)
    assert res["aplicadas"] == 1
    yt.videos.assert_not_called()


def test_sanitizar_descricao_youtube_remove_proibidos_e_respeita_limite():
    bruto = "Linha 1 -> destino --> <script>tag</script>\x00\x07\nLinha 2 <- volta => fim"
    limpo = psl.sanitizar_descricao_youtube(bruto)
    assert "<" not in limpo
    assert ">" not in limpo
    assert "->" not in limpo
    assert "\x00" not in limpo
    assert "→" in limpo
    assert "←" in limpo

    # Texto com acentos (> 5000 bytes UTF-8) deve respeitar o limite em bytes e chars
    longo_utf8 = "é" * 5200
    truncado = psl.sanitizar_descricao_youtube(longo_utf8)
    assert len(truncado) <= psl.MAX_CHAR_DESCRICAO
    assert len(truncado.encode("utf-8")) <= 4900


class TestRadarAntiLoop(unittest.TestCase):
    def test_resgatar_fonte_curto_cancela_download_e_persiste_inelegivel(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            temp_dir = tmp / "temp"
            temp_dir.mkdir()
            video_nome = "20261215_curto123456_debate.mp4"
            (temp_dir / "20261215_curto123456_debate.srt").write_text(
                "1\n00:00:00,000 --> 00:00:02,000\nTexto\n", encoding="utf-8"
            )
            inelegiveis_file = temp_dir / "longos_inelegiveis.json"
            extract_calls = []

            class FakeYoutubeDL:
                def __init__(self, opts):
                    self.opts = opts

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc_val, exc_tb):
                    return False

                def extract_info(self, url, download=False):
                    extract_calls.append((url, download))
                    return {"duration": 169}

                def download(self, urls):
                    raise AssertionError("Não deveria baixar vídeo com duração abaixo do mínimo")

            with (
                patch.object(psl, "BASE_DIR", tmp),
                patch.object(psl, "TEMP_DIR", temp_dir),
                patch.object(manifesto, "LONGOS_INELEGIVEIS_FILE", inelegiveis_file),
                patch.object(psl.yt_dlp, "YoutubeDL", FakeYoutubeDL),
            ):
                destino = psl.resgatar_fonte(video_nome, simular=False)

            self.assertIsNone(destino)
            self.assertEqual(
                extract_calls,
                [("https://www.youtube.com/watch?v=curto123456", False)],
            )
            self.assertFalse((temp_dir / video_nome).exists())
            self.assertTrue(inelegiveis_file.exists())
            dados = json.loads(inelegiveis_file.read_text(encoding="utf-8"))
            self.assertIn("curto123456", dados)
            self.assertEqual(dados["curto123456"]["status"], manifesto.STATUS_LONGO_INELEGIVEL_CURTO)
            self.assertEqual(dados["curto123456"]["duracao_seg"], 169)
            self.assertEqual(dados["curto123456"]["duracao_minima_seg"], 600)
            self.assertEqual(dados["curto123456"]["origem"], "ponte_shorts_longos")

    def test_resgatar_fonte_ja_inelegivel_retorna_none_sem_instanciar_ytdlp(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            temp_dir = tmp / "temp"
            temp_dir.mkdir()
            video_nome = "20261215_curto123456_debate.mp4"
            (temp_dir / "20261215_curto123456_debate.srt").write_text(
                "1\n00:00:00,000 --> 00:00:02,000\nTexto\n", encoding="utf-8"
            )
            inelegiveis_file = temp_dir / "longos_inelegiveis.json"
            inelegiveis_file.write_text(
                json.dumps(
                    {
                        "curto123456": {
                            "video_id": "curto123456",
                            "video_path": video_nome,
                            "status": "inelegivel_curto",
                            "duracao_seg": 169,
                        }
                    }
                ),
                encoding="utf-8",
            )

            with (
                patch.object(psl, "BASE_DIR", tmp),
                patch.object(psl, "TEMP_DIR", temp_dir),
                patch.object(manifesto, "LONGOS_INELEGIVEIS_FILE", inelegiveis_file),
                patch.object(
                    psl.yt_dlp,
                    "YoutubeDL",
                    side_effect=AssertionError("Não deveria instanciar yt_dlp para vídeo inelegível"),
                ),
            ):
                destino = psl.resgatar_fonte(video_nome, simular=False)

            self.assertIsNone(destino)

    def test_resgatar_fonte_elegivel_baixa_e_retorna_destino(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            temp_dir = tmp / "temp"
            temp_dir.mkdir()
            video_nome = "20261215_longo123456_debate.mp4"
            (temp_dir / "20261215_longo123456_debate.srt").write_text(
                "1\n00:00:00,000 --> 00:00:02,000\nTexto\n", encoding="utf-8"
            )
            inelegiveis_file = temp_dir / "longos_inelegiveis.json"
            download_calls = []

            class FakeYoutubeDL:
                def __init__(self, opts):
                    self.opts = opts

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc_val, exc_tb):
                    return False

                def extract_info(self, url, download=False):
                    return {"duration": 900}

                def download(self, urls):
                    download_calls.append(list(urls))
                    (temp_dir / video_nome).write_bytes(b"ok")

            with (
                patch.object(psl, "BASE_DIR", tmp),
                patch.object(psl, "TEMP_DIR", temp_dir),
                patch.object(manifesto, "LONGOS_INELEGIVEIS_FILE", inelegiveis_file),
                patch.object(psl.yt_dlp, "YoutubeDL", FakeYoutubeDL),
            ):
                destino = psl.resgatar_fonte(video_nome, simular=False)

            self.assertEqual(destino, temp_dir / video_nome)
            self.assertEqual(download_calls, [["https://www.youtube.com/watch?v=longo123456"]])
            self.assertFalse(inelegiveis_file.exists())

    def test_calcular_demanda_longos_exclui_video_inelegivel(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            inelegiveis_file = Path(tmpdir) / "longos_inelegiveis.json"
            inelegiveis_file.write_text(
                json.dumps(
                    {
                        "AAAAAAAAAAA": {
                            "video_id": "AAAAAAAAAAA",
                            "status": "inelegivel_curto",
                            "duracao_seg": 169,
                        }
                    }
                ),
                encoding="utf-8",
            )
            agora = _agora()
            s1 = _short("s1", 1500, vp="20261206_AAAAAAAAAAA_v.mp4")
            s2 = _short("s2", 800, vp="20261206_BBBBBBBBBBB_v.mp4")
            extras = [_short(f"e{i}", 60 + i, vp=f"20261206_EXT{i:08d}_v.mp4") for i in range(10)]

            with patch.object(manifesto, "LONGOS_INELEGIVEIS_FILE", inelegiveis_file):
                demanda = psl.calcular_demanda_longos([s1, s2] + extras, agora=agora)

            chaves = [d["chave_video"] for d in demanda]
            self.assertNotIn("AAAAAAAAAAA", chaves)
            self.assertIn("BBBBBBBBBBB", chaves)

    def test_executar_radar_pula_curto_resgata_proximo_elegivel_e_atualiza_demanda(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            temp_dir = tmp / "temp"
            temp_dir.mkdir()
            demanda_file = temp_dir / "demanda_longos.json"
            inelegiveis_file = temp_dir / "longos_inelegiveis.json"

            vp_curto = "20261215_CURt1234567_curto.mp4"
            vp_longo = "20261215_LONg1234567_longo.mp4"
            (temp_dir / "20261215_CURt1234567_curto.srt").write_text(
                "1\n00:00:00,000 --> 00:00:02,000\nCurto\n", encoding="utf-8"
            )
            (temp_dir / "20261215_LONg1234567_longo.srt").write_text(
                "1\n00:00:00,000 --> 00:00:02,000\nLongo\n", encoding="utf-8"
            )

            agora_iso_utc = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

            def _mk_short(sid, views, vp):
                return {
                    "id": sid,
                    "tipo": "corte",
                    "status": "publicado",
                    "youtube_video_id": f"yt_{sid}",
                    "video_path": vp,
                    "title": f"Short {sid}",
                    "categoria_editorial": "POLITICA_BRASILIA",
                    "agendado_para_utc": agora_iso_utc,
                    "metricas_yt": {"views": views},
                    "tags_seo": ["lula", "senado"],
                    "queries_busca": [],
                }

            tarefas = [
                _mk_short("s_curto", 2500, vp_curto),
                _mk_short("s_longo", 1200, vp_longo),
            ] + [
                _mk_short(f"s_extra_{i}", 60 + i, f"20261215_EXT{i:08d}_x.mp4")
                for i in range(10)
            ]

            class FakeYoutubeDL:
                def __init__(self, opts):
                    self.opts = opts

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc_val, exc_tb):
                    return False

                def extract_info(self, url, download=False):
                    if "CURt1234567" in url:
                        return {"duration": 169}
                    return {"duration": 900}

                def download(self, urls):
                    if any("CURt1234567" in u for u in urls):
                        raise AssertionError("Não deveria baixar o vídeo curto")
                    if any("LONg1234567" in u for u in urls):
                        (temp_dir / vp_longo).write_bytes(b"resgatado")

            with (
                patch.object(psl, "BASE_DIR", tmp),
                patch.object(psl, "TEMP_DIR", temp_dir),
                patch.object(psl, "DEMANDA_FILE", demanda_file),
                patch.object(manifesto, "LONGOS_INELEGIVEIS_FILE", inelegiveis_file),
                patch.object(manifesto, "carregar", return_value=tarefas),
                patch.object(psl.yt_dlp, "YoutubeDL", FakeYoutubeDL),
            ):
                demanda_final = psl.executar_radar(simular=False, resgatar=True)

            self.assertTrue(inelegiveis_file.exists())
            ineleg = json.loads(inelegiveis_file.read_text(encoding="utf-8"))
            self.assertIn("CURt1234567", ineleg)
            self.assertFalse((temp_dir / vp_curto).exists())
            self.assertTrue((temp_dir / vp_longo).exists())

            demanda_disco = json.loads(demanda_file.read_text(encoding="utf-8"))
            chaves_disco = [d["chave_video"] for d in demanda_disco]
            self.assertNotIn("CURt1234567", chaves_disco)
            self.assertIn("LONg1234567", chaves_disco)
            self.assertNotIn("CURt1234567", [d["chave_video"] for d in demanda_final])


if __name__ == "__main__":
    unittest.main()
