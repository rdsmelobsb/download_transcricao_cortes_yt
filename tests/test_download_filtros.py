import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import download


CANAIS_PATH = Path(__file__).resolve().parent.parent / "canais.json"


class TestDownloadFiltros(unittest.TestCase):
    def test_bloqueia_titulos_culturais_reais_na_tv_senado(self):
        canais = json.loads(CANAIS_PATH.read_text(encoding="utf-8"))
        senado = next(c for c in canais if c.get("nome") == "SENADO FEDERAL")
        bloqueadas = download.combinar_palavras_bloqueadas(senado)
        filtro = download.criar_filtro_video(
            duracao_min=senado.get("duracao_min_segundos"),
            duracao_max=senado.get("duracao_max_segundos"),
            palavras_bloqueadas=bloqueadas,
            palavras_obrigatorias=senado.get("palavras_obrigatorias"),
        )

        bloqueados = [
            "Regina Dalcastagnè fala do seu livro 'Uma História da Literatura Brasileira Contemporânea'",
            "Apneia - Romance de Esther Faingold reúne questões religiosas",
            "Concerto celebra música brasileira",
            "Exposição de poesia no Congresso",
        ]
        for titulo in bloqueados:
            with self.subTest(titulo=titulo):
                motivo = filtro({"title": titulo, "duration": 900}, incomplete=False)
                self.assertIsNotNone(motivo)

        motivo_valido = filtro(
            {
                "title": "PEC do Fundo Constitucional do DF dará mais autonomia ao Distrito Federal",
                "duration": 900,
            },
            incomplete=False,
        )
        self.assertIsNone(motivo_valido)

    def test_fronteira_inicio_palavra_evita_falso_positivo_de_substring(self):
        filtro = download.criar_filtro_video(
            palavras_bloqueadas=["arte", "coral", "livro"],
        )

        self.assertIsNone(
            filtro(
                {
                    "title": "Maior parte dos trabalhadores garante carteira assinada",
                    "duration": 300,
                },
                incomplete=False,
            )
        )
        self.assertIsNone(
            filtro(
                {
                    "title": "Departamento fiscal debate imposto",
                    "duration": 300,
                },
                incomplete=False,
            )
        )
        self.assertIsNone(
            filtro(
                {
                    "title": "Reforma eleitoral no Senado",
                    "duration": 300,
                },
                incomplete=False,
            )
        )

        self.assertIsNotNone(
            filtro(
                {
                    "title": "Festival de arte contemporânea",
                    "duration": 300,
                },
                incomplete=False,
            )
        )
        self.assertIsNotNone(
            filtro(
                {
                    "title": "Lançamento de livros",
                    "duration": 300,
                },
                incomplete=False,
            )
        )

    def test_combinar_palavras_bloqueadas_mescla_padrao_deduplica_e_respeita_opt_out(self):
        combinada = download.combinar_palavras_bloqueadas(
            {"palavras_bloqueadas": ["Música", "sessao solene", "LIVRO"]}
        )
        norm = [download._normalizar_texto(t) for t in combinada]
        self.assertIn("sessao solene", norm)
        self.assertEqual(norm.count("musica"), 1)
        self.assertEqual(norm.count("livro"), 1)
        for termo in download.PALAVRAS_BLOQUEADAS_PADRAO:
            self.assertIn(download._normalizar_texto(termo), norm)

        opt_out = download.combinar_palavras_bloqueadas(
            {
                "usar_bloqueios_padrao": False,
                "palavras_bloqueadas": ["coral", "CORAL"],
            }
        )
        self.assertEqual([download._normalizar_texto(t) for t in opt_out], ["coral"])

    def test_canais_json_contem_termos_culturais_nos_canais_institucionais(self):
        canais = json.loads(CANAIS_PATH.read_text(encoding="utf-8"))
        por_nome = {c["nome"]: c for c in canais}
        self.assertIn("LIVES DO LULA", por_nome)

        termos_esperados = {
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
        }
        for nome_canal in ("TV BRASIL", "GOV.BR", "CAMARA DOS DEPUTADOS", "SENADO FEDERAL"):
            with self.subTest(canal=nome_canal):
                bloqueadas_norm = {
                    download._normalizar_texto(t)
                    for t in por_nome[nome_canal].get("palavras_bloqueadas", [])
                }
                self.assertTrue(
                    termos_esperados.issubset(bloqueadas_norm),
                    f"Faltando em {nome_canal}: {sorted(termos_esperados - bloqueadas_norm)}",
                )

    def test_bloqueia_esportes_na_tv_brasil_mesmo_com_patrocinio_petrobras(self):
        canais = json.loads(CANAIS_PATH.read_text(encoding="utf-8"))
        tv_brasil = next(c for c in canais if c.get("nome") == "TV BRASIL")
        bloqueadas = download.combinar_palavras_bloqueadas(tv_brasil)
        filtro = download.criar_filtro_video(
            duracao_min=tv_brasil.get("duracao_min_segundos"),
            duracao_max=tv_brasil.get("duracao_max_segundos"),
            palavras_bloqueadas=bloqueadas,
            palavras_obrigatorias=tv_brasil.get("palavras_obrigatorias"),
        )

        esportivos = [
            "MELHORES MOMENTOS | INTERNACIONAL 3 X 0 VASCO | COPINHA F PETROBRAS",
            "MELHORES MOMENTOS | FERROVIÁRIA 3 X 0 SÃO PAULO | COPINHA F PETROBRAS",
            "MELHORES MOMENTOS | BOTAFOGO 0 X 2 INTERNACIONAL | COPINHA F PETROBRAS",
            "Brasileirão Série A: rodada decisiva no futebol brasileiro",
            "Torneio de futebol de areia | Petrobras",
            "Campeonato Brasileiro: Petrobras amplia patrocínio",
            "Flamengo 2 x 1 Palmeiras com apoio da Petrobras",
            "Grêmio 1 x 3 Bahia | Petrobras",
        ]
        for titulo in esportivos:
            with self.subTest(bloqueado=titulo):
                self.assertIsNotNone(filtro({"title": titulo, "duration": 600}, incomplete=False))

        politicos_validos = [
            "Lula anuncia novo investimento da Petrobras e redução nos combustíveis",
            "Projeto X 2026 da Petrobras no Congresso",
            "Raio X 100% digital do SUS e governo",
            "Raio X 1º lugar no governo federal",
        ]
        for titulo in politicos_validos:
            with self.subTest(liberado=titulo):
                self.assertIsNone(filtro({"title": titulo, "duration": 600}, incomplete=False))

    def test_canais_json_tv_brasil_e_padrao_contem_termos_esportivos(self):
        termos_universais = {
            "melhores momentos",
            "copinha",
            "campeonato",
            "futebol",
            "brasileirao",
        }
        termos_placar_tv_brasil = {"x 0", "x 1", "x 2", "x 3"}
        termos_tv_brasil = termos_universais | termos_placar_tv_brasil

        padrao_norm = {download._normalizar_texto(t) for t in download.PALAVRAS_BLOQUEADAS_PADRAO}
        self.assertTrue(
            termos_universais.issubset(padrao_norm),
            f"Faltando em PALAVRAS_BLOQUEADAS_PADRAO: {sorted(termos_universais - padrao_norm)}",
        )

        combinada_tv_brasil = {
            download._normalizar_texto(t)
            for t in download.combinar_palavras_bloqueadas(
                {"nome": "TV BRASIL", "url": "https://www.youtube.com/@tvbrasil/videos"}
            )
        }
        self.assertTrue(
            termos_tv_brasil.issubset(combinada_tv_brasil),
            f"Faltando em combinar_palavras_bloqueadas(TV BRASIL): {sorted(termos_tv_brasil - combinada_tv_brasil)}",
        )

        canais = json.loads(CANAIS_PATH.read_text(encoding="utf-8"))
        tv_brasil = next(c for c in canais if c.get("nome") == "TV BRASIL")
        tv_brasil_norm = {
            download._normalizar_texto(t) for t in tv_brasil.get("palavras_bloqueadas", [])
        }
        self.assertTrue(
            termos_tv_brasil.issubset(tv_brasil_norm),
            f"Faltando em TV BRASIL (canais.json): {sorted(termos_tv_brasil - tv_brasil_norm)}",
        )

    def test_placares_stf_no_senado_nao_sao_bloqueados_por_x_0_a_3(self):
        canais = json.loads(CANAIS_PATH.read_text(encoding="utf-8"))
        senado = next(c for c in canais if c.get("nome") == "SENADO FEDERAL")
        filtro_senado = download.criar_filtro_video(
            duracao_min=senado.get("duracao_min_segundos"),
            duracao_max=senado.get("duracao_max_segundos"),
            palavras_bloqueadas=download.combinar_palavras_bloqueadas(senado),
            palavras_obrigatorias=senado.get("palavras_obrigatorias"),
        )
        for titulo in (
            "STF decide por 11 x 0 revisão de aposentadoria",
            "Placar de 6 x 2 no STF sobre piso salarial",
        ):
            with self.subTest(titulo=titulo):
                self.assertIsNone(filtro_senado({"title": titulo, "duration": 600}, incomplete=False))

    def test_opcoes_base_ydl_limita_resolucao_a_1080p(self):
        opts = download._opcoes_base_ydl("temp/%(id)s.%(ext)s")
        self.assertEqual(
            opts["format"],
            "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        )

    def test_monitorar_canais_propaga_formato_1080p_ao_yt_dlp(self):
        opts_recebidas = []

        class _FakeYDL:
            def __init__(self, opts):
                opts_recebidas.append(opts)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def download(self, urls):
                return 0

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg = tmp / "canais.json"
            cfg.write_text(
                json.dumps([{"nome": "TV BRASIL", "url": "https://www.youtube.com/@tvbrasil/videos", "ativo": True}]),
                encoding="utf-8",
            )
            with (
                patch.object(download, "TEMP_DIR", tmp),
                patch.object(download, "ARCHIVE_FILE", tmp / "archive.txt"),
                patch.object(download.yt_dlp, "YoutubeDL", side_effect=_FakeYDL),
            ):
                download.monitorar_canais(config_path=cfg, dry_run=True)

        self.assertEqual(len(opts_recebidas), 1)
        self.assertEqual(
            opts_recebidas[0]["format"],
            "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        )

    def test_bloqueia_concurso_eu_e_a_lei_na_camara_sem_bloquear_concurso_publico(self):
        canais = json.loads(CANAIS_PATH.read_text(encoding="utf-8"))
        camara = next(c for c in canais if c.get("nome") == "CAMARA DOS DEPUTADOS")
        filtro = download.criar_filtro_video(
            duracao_min=camara.get("duracao_min_segundos"),
            duracao_max=camara.get("duracao_max_segundos"),
            palavras_bloqueadas=download.combinar_palavras_bloqueadas(camara),
            palavras_obrigatorias=camara.get("palavras_obrigatorias"),
        )
        self.assertIsNotNone(
            filtro({"title": "1º Concurso Eu e a Lei - Professores - entrevista dos vencedores", "duration": 1200}, incomplete=False)
        )
        self.assertIsNone(
            filtro({"title": "Câmara aprova novas regras para concurso público federal", "duration": 600}, incomplete=False)
        )

    def test_bloqueia_lifestyle_saude_na_tv_senado_preservando_pautas_legislativas(self):
        canais = json.loads(CANAIS_PATH.read_text(encoding="utf-8"))
        senado = next(c for c in canais if c.get("nome") == "SENADO FEDERAL")
        filtro = download.criar_filtro_video(
            duracao_min=senado.get("duracao_min_segundos"),
            duracao_max=senado.get("duracao_max_segundos"),
            palavras_bloqueadas=download.combinar_palavras_bloqueadas(senado),
            palavras_obrigatorias=senado.get("palavras_obrigatorias"),
            palavras_bloqueadas_condicionais=download.combinar_palavras_bloqueadas_lifestyle(senado),
            palavras_excecao_condicional=senado.get("palavras_excecao_legislativa"),
        )

        bloqueados = [
            "O autocuidado - você cuida da sua saúde?",
            "Bem-estar e qualidade de vida na TV Senado",
            "Plantas medicinais e bem-estar no dia a dia",
            "Dicas de saúde emocional e sustentabilidade no trabalho",
        ]
        for titulo in bloqueados:
            with self.subTest(bloqueado=titulo):
                motivo = filtro({"title": titulo, "duration": 900}, incomplete=False)
                self.assertIsNotNone(motivo)
                self.assertIn("filtro editorial lifestyle", motivo)

        preservados = [
            "Senado aprova PL sobre autocuidado e atendimento no SUS",
            "PEC da qualidade de vida no trabalho entra em votação",
            "Anvisa debate regras de bem-estar e medicamentos",
        ]
        for titulo in preservados:
            with self.subTest(preservado=titulo):
                self.assertIsNone(filtro({"title": titulo, "duration": 900}, incomplete=False))

    def test_termo_excecao_palavra_exata_evita_falsos_positivos(self):
        self.assertFalse(download._termo_excecao_casa_titulo("pl", "plantas medicinais e bem-estar"))
        self.assertFalse(download._termo_excecao_casa_titulo("sus", "sustentabilidade e saude emocional"))
        self.assertTrue(download._termo_excecao_casa_titulo("pl", "senado aprova pl sobre autocuidado"))
        self.assertTrue(download._termo_excecao_casa_titulo("sus", "atendimento no sus em debate"))

    def test_combinar_palavras_bloqueadas_lifestyle_mescla_deduplica_e_opt_out(self):
        combinada = download.combinar_palavras_bloqueadas_lifestyle(
            {"palavras_bloqueadas_lifestyle": ["Autocuidado", "terapia holistica", "BEM-ESTAR"]}
        )
        norm = [download._normalizar_texto(t) for t in combinada]
        self.assertIn("terapia holistica", norm)
        self.assertEqual(norm.count("autocuidado"), 1)
        self.assertEqual(norm.count("bem-estar"), 1)
        for termo in download.PALAVRAS_BLOQUEADAS_LIFESTYLE_SAUDE:
            self.assertIn(download._normalizar_texto(termo), norm)

        opt_out = download.combinar_palavras_bloqueadas_lifestyle(
            {
                "usar_bloqueios_padrao": False,
                "palavras_bloqueadas_lifestyle": ["autocuidado", "AUTOCUIDADO"],
            }
        )
        self.assertEqual([download._normalizar_texto(t) for t in opt_out], ["autocuidado"])

    def test_monitorar_canais_aplica_filtro_condicional_lifestyle(self):
        opts_recebidas = []

        class _FakeYDL:
            def __init__(self, opts):
                opts_recebidas.append(opts)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def download(self, urls):
                return 0

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg = tmp / "canais.json"
            cfg.write_text(
                json.dumps([{"nome": "SENADO FEDERAL", "url": "https://www.youtube.com/@tvsenado/videos", "ativo": True}]),
                encoding="utf-8",
            )
            with (
                patch.object(download, "TEMP_DIR", tmp),
                patch.object(download, "ARCHIVE_FILE", tmp / "archive.txt"),
                patch.object(download.yt_dlp, "YoutubeDL", side_effect=_FakeYDL),
            ):
                download.monitorar_canais(config_path=cfg, dry_run=True)

        self.assertEqual(len(opts_recebidas), 1)
        match_filter = opts_recebidas[0]["match_filter"]
        self.assertIsNotNone(
            match_filter({"title": "O autocuidado - você cuida da sua saúde?", "duration": 900}, incomplete=False)
        )
        self.assertIsNone(
            match_filter({"title": "Senado aprova PL sobre autocuidado e atendimento no SUS", "duration": 900}, incomplete=False)
        )


if __name__ == "__main__":
    unittest.main()
