from datetime import datetime, timedelta
from unittest.mock import MagicMock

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
