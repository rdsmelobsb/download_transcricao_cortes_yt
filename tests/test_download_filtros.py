import json
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
