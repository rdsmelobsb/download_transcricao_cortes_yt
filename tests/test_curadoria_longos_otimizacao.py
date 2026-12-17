import io
import json
import os
import tempfile
import unittest
import warnings
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import curadoria_longos


class TestCuradoriaLongosOtimizacao(unittest.TestCase):
    def test_selecionar_metadados_longo_escolhe_melhor_packaging_e_melhor_hook(self):
        dados = {
            "start_hhmmss": "00:10:00",
            "end_hhmmss": "00:20:00",
            "opcoes_packaging": [
                {
                    "title": "Lula anuncia corte de impostos para trabalhadores no Senado",
                    "selo_destaque": "URGENTE",
                    "linha_principal": "LULA ANUNCIA CORTE DE IMPOSTOS",
                    "linha_secundaria": "PARA TRABALHADORES NO SENADO HOJE",
                    "titulo_capa": "CORTES NO SENADO",
                },
                {
                    "title": "Senado vota corte de R$ 70 bi nos juros em 2027?",
                    "selo_destaque": "URGENTE",
                    "linha_principal": "SENADO REAGE:",
                    "linha_secundaria": "QUEM PAGA A CONTA?",
                    "titulo_capa": "SENADO REAGE: QUEM PAGA?",
                },
            ],
            "opcoes_narracao_intro": [
                "Olá, você está no Política Direta. Hoje vamos falar sobre economia no Senado.",
                "Uma mudança de 1% nos juros custa R$ 70 bilhões e pode travar o seu salário em 2027. Veja o que o Senado decidiu agora e por que isso pesa no seu bolso.",
            ],
            "titulo_cartela_l1": "JUROS E ORÇAMENTO",
            "titulo_cartela_l2": "Senado debate impacto de R$ 70 bilhões no seu bolso",
            "resumo_topo_seo": "Senado vota corte de R$ 70 bilhões nos juros em 2027 e debate impacto no salário.",
            "queries_busca": ["senado juros 2027", "corte 70 bilhoes juros", "impacto salario"],
            "tags_seo": ["#juros", "senado federal", "economia brasil", "salário", "orçamento 2027", "brasília"],
            "capitulos": [
                {"timestamp_hhmmss": "00:10:00", "titulo": "Início do debate"},
                {"timestamp_hhmmss": "00:13:00", "titulo": "Custo de R$ 70 bilhões"},
                {"timestamp_hhmmss": "00:17:00", "titulo": "Votação no Senado"},
            ],
            "texto_publicacao": "Debate completo no Senado.\n\nO que você acha?\n\nComente abaixo.",
            "hashtags": "#PolíticaDireta #Senado #Economia #Juros #Brasil",
        }
        meta = curadoria_longos.selecionar_metadados_longo(dados)
        self.assertEqual(meta["linha_principal"], "SENADO REAGE:")
        self.assertNotIn("selo_destaque", meta)
        self.assertGreaterEqual(meta["packaging_score"], 80)
        self.assertFalse(meta["texto_narracao_intro"].startswith("Olá"))
        self.assertGreaterEqual(meta["hook_score"], 72)
        self.assertGreaterEqual(meta["seo_score"], 70)
        self.assertTrue(all(not t.startswith("#") for t in meta["tags_seo"]))
        self.assertEqual(len(meta["capitulos_brutos"]), 3)

    def test_selecionar_metadados_longo_fallback_formato_legado(self):
        dados = {
            "start_hhmmss": "00:05:00",
            "end_hhmmss": "00:15:00",
            "title": "Lula discursa sobre economia em Brasília",
            "titulo_capa": "RECADO DIRETO: 'ECONOMIA REAL'",
            "texto_narracao_intro": "Veja os principais trechos do pronunciamento oficial em Brasília.",
            "titulo_cartela_l1": "ECONOMIA REAL",
            "titulo_cartela_l2": "Pronunciamento oficial em Brasília",
            "selo_destaque": "AO VIVO",
            "linha_principal": "ECONOMIA REAL",
            "linha_secundaria": "O QUE MUDA AGORA",
            "texto_publicacao": "Resumo do discurso.\n\nComente sua opinião.",
            "hashtags": "#PolíticaDireta #Economia #Lula #Brasília #Notícias",
        }
        meta = curadoria_longos.selecionar_metadados_longo(dados)
        self.assertEqual(meta["title"], dados["title"])
        self.assertEqual(meta["capitulos_brutos"], [])
        self.assertIsInstance(meta["packaging_score"], int)
        self.assertIsInstance(meta["hook_score"], int)
        self.assertIsInstance(meta["seo_score"], int)

    def test_curar_e_renderizar_longo_calcula_capitulos_com_offset_real_do_render(self):
        payload = {
            "nota_afinidade": 92,
            "categoria_editorial": "ECONOMIA_BOLSO",
            "justificativa_afinidade": "Impacto direto nos juros e salário.",
            "start_hhmmss": "00:10:00",
            "end_hhmmss": "00:20:00",
            "opcoes_packaging": [
                {
                    "title": "Senado vota corte de R$ 70 bi nos juros em 2027?",
                    "selo_destaque": "URGENTE",
                    "linha_principal": "SENADO REAGE:",
                    "linha_secundaria": "QUEM PAGA A CONTA?",
                    "titulo_capa": "SENADO REAGE: QUEM PAGA?",
                }
            ],
            "opcoes_narracao_intro": [
                "Uma mudança de 1% nos juros custa R$ 70 bilhões e pode travar o seu salário em 2027. Veja o que o Senado decidiu."
            ],
            "titulo_cartela_l1": "JUROS E ORÇAMENTO",
            "titulo_cartela_l2": "Senado debate impacto de R$ 70 bilhões",
            "resumo_topo_seo": "Senado vota corte de R$ 70 bilhões nos juros em 2027.",
            "queries_busca": ["senado juros 2027", "corte 70 bilhoes"],
            "tags_seo": ["senado", "juros", "economia", "orçamento", "salário", "brasília"],
            "capitulos": [
                {"timestamp_hhmmss": "00:10:00", "titulo": "Início do debate"},
                {"timestamp_hhmmss": "00:13:00", "titulo": "Custo de R$ 70 bilhões"},
                {"timestamp_hhmmss": "00:17:00", "titulo": "Votação no Senado"},
            ],
            "texto_publicacao": "Debate completo no Senado.",
            "hashtags": "#PolíticaDireta #Senado #Economia #Juros #Brasil",
        }
        fake_resp = SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))
        chamadas_api = []

        def fake_generate_content(**kwargs):
            chamadas_api.append(kwargs)
            return fake_resp

        fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate_content))
        salvos = []

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vid = tmp / "20261201_abc12345678_senado.mp4"
            srt = tmp / "20261201_abc12345678_senado.srt"
            vid.write_bytes(b"0")
            srt.write_text("1\n00:10:00,000 --> 00:10:05,000\nDebate.\n", encoding="utf-8")

            vetados_file = tmp / "videos_vetados.json"
            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(curadoria_longos, "TEMP_DIR", tmp),
                patch.object(curadoria_longos, "OUTPUT_DIR", tmp / "out"),
                patch.object(curadoria_longos, "HISTORICO_SRT_FILE", tmp / "historico_srt_analisados.txt"),
                patch.object(curadoria_longos, "_duracao_video_segundos", return_value=1500.0),
                patch.object(curadoria_longos.manifesto, "carregar", return_value=[]),
                patch.object(curadoria_longos.manifesto, "salvar", side_effect=lambda x: salvos.append(list(x))),
                patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", vetados_file),
                patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", tmp / "longos_inelegiveis.json"),
                patch.object(curadoria_longos.genai, "Client", return_value=fake_client),
                patch.object(
                    curadoria_longos.render_longo,
                    "renderizar_video_longo_com_metadados",
                    return_value={
                        "video_path": tmp / "out" / "longo_abc12345678_auto.mp4",
                        "offset_conteudo_seg": 28.0,
                        "duracao_total_seg": 628.0,
                    },
                ),
                patch.object(curadoria_longos.gerar_thumbnail_longo, "gerar_thumbnail_longo", return_value=tmp / "out" / "thumb.jpg"),
                patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            ):
                gerados = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=False)

        out_txt = buf.getvalue()
        self.assertEqual(gerados, 1)
        self.assertEqual(len(chamadas_api), 1)
        self.assertEqual(chamadas_api[0]["model"], curadoria_longos.MODELO_GEMINI_PADRAO)
        self.assertIn("google.genai", out_txt)
        self.assertIn("Curadoria de longos concluída", out_txt)
        self.assertEqual(len(salvos), 1)
        tarefa = salvos[0][0]
        self.assertTrue(tarefa["capitulos_validos"])
        self.assertTrue(tarefa["capitulos_texto"].startswith("00:00 Abertura e contexto"))
        self.assertIn("00:28 Início do debate", tarefa["capitulos_texto"])
        self.assertIn("packaging_score", tarefa)
        self.assertIn("hook_score", tarefa)
        self.assertIn("seo_score", tarefa)
        self.assertIn("tags_seo", tarefa)
        self.assertIn("resumo_topo_seo", tarefa)
        self.assertEqual(tarefa["nota_afinidade"], 92)
        self.assertEqual(tarefa["categoria_editorial"], "ECONOMIA_BOLSO")

    def test_sem_future_warning_e_logs_explicitos_sem_candidatos_e_duracao_curta(self):
        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter("always", FutureWarning)
            import importlib
            importlib.reload(curadoria_longos)

        dep_warnings = [w for w in captured if "generativeai" in str(w.message).lower()]
        self.assertEqual(dep_warnings, [])

        # Caso 1: pasta temp vazia -> log explícito
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(curadoria_longos, "TEMP_DIR", tmp),
                patch.object(curadoria_longos, "HISTORICO_SRT_FILE", tmp / "historico_srt_analisados.txt"),
                patch.object(curadoria_longos.manifesto, "carregar", return_value=[]),
                patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", tmp / "videos_vetados.json"),
                patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", tmp / "longos_inelegiveis.json"),
                patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            ):
                gerados = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=True)
            self.assertEqual(gerados, 0)
            self.assertIn("nenhum vídeo original elegível", buf.getvalue().lower())

        # Caso 2: candidato com duração < 600s -> log explícito
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            (tmp / "20261205_curto123456_clip.mp4").write_bytes(b"0")
            (tmp / "20261205_curto123456_clip.srt").write_text("1\n00:00:00,000 --> 00:00:05,000\nOi\n", encoding="utf-8")
            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(curadoria_longos, "TEMP_DIR", tmp),
                patch.object(curadoria_longos, "HISTORICO_SRT_FILE", tmp / "historico_srt_analisados.txt"),
                patch.object(curadoria_longos, "_duracao_video_segundos", return_value=240.0),
                patch.object(curadoria_longos.manifesto, "carregar", return_value=[]),
                patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", tmp / "videos_vetados.json"),
                patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", tmp / "longos_inelegiveis.json"),
                patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            ):
                gerados = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=True)
            self.assertEqual(gerados, 0)
            self.assertIn("inferior ao mínimo de 10 min", buf.getvalue().lower())
            self.assertIn("curadoria de longos concluída", buf.getvalue().lower())

    def test_curar_longo_pula_video_presente_em_videos_vetados_sem_chamar_gemini(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vid = tmp / "20261205_SLPsUhsl1JM_Regina_Dalcastagne_livro.mp4"
            srt = tmp / "20261205_SLPsUhsl1JM_Regina_Dalcastagne_livro.srt"
            vid.write_bytes(b"0")
            srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nLiteratura.\n", encoding="utf-8")
            vetados_file = tmp / "videos_vetados.json"
            vetados_file.write_text(
                json.dumps(
                    {
                        "SLPsUhsl1JM": {
                            "video_id": "SLPsUhsl1JM",
                            "video_path": vid.name,
                            "motivo": "Vetado na Etapa 4",
                            "origem": "analisar_srt",
                        }
                    }
                ),
                encoding="utf-8",
            )

            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(curadoria_longos, "TEMP_DIR", tmp),
                patch.object(curadoria_longos, "HISTORICO_SRT_FILE", tmp / "historico_srt_analisados.txt"),
                patch.object(curadoria_longos.manifesto, "carregar", return_value=[]),
                patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", vetados_file),
                patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", tmp / "longos_inelegiveis.json"),
                patch.object(curadoria_longos, "_duracao_video_segundos", side_effect=AssertionError("Não deveria medir duração")),
                patch.object(curadoria_longos.genai, "Client", side_effect=AssertionError("Não deveria chamar Gemini")),
                patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            ):
                gerados = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=False)

            self.assertEqual(gerados, 0)
            self.assertIn("vetado", buf.getvalue().lower())

    def test_curar_longo_pula_video_com_todos_cortes_descartados_no_manifesto_sem_chamar_gemini(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vid = tmp / "20261205_DESc1234567_Pauta_morna.mp4"
            srt = tmp / "20261205_DESc1234567_Pauta_morna.srt"
            vid.write_bytes(b"0")
            srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nAta.\n", encoding="utf-8")
            tarefas_manifesto = [
                {
                    "id": "DESc1234567_1",
                    "video_path": vid.name,
                    "status": curadoria_longos.manifesto.STATUS_DESCARTADO,
                    "nota_afinidade": 60,
                }
            ]

            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(curadoria_longos, "TEMP_DIR", tmp),
                patch.object(curadoria_longos, "HISTORICO_SRT_FILE", tmp / "historico_srt_analisados.txt"),
                patch.object(curadoria_longos.manifesto, "carregar", return_value=tarefas_manifesto),
                patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", tmp / "videos_vetados.json"),
                patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", tmp / "longos_inelegiveis.json"),
                patch.object(curadoria_longos, "_duracao_video_segundos", side_effect=AssertionError("Não deveria medir duração")),
                patch.object(curadoria_longos.genai, "Client", side_effect=AssertionError("Não deveria chamar Gemini")),
                patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            ):
                gerados = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=False)

            self.assertEqual(gerados, 0)
            self.assertIn("descartados", buf.getvalue().lower())

    def test_curar_longo_bloqueia_e_registra_veto_em_vetado_nota_baixa_fora_nicho_e_omissao(self):
        base_bloco = {
            "start_hhmmss": "00:08:00",
            "end_hhmmss": "00:17:00",
            "title": "Entrevista sobre literatura contemporânea",
        }
        cenarios = [
            (
                "vetado_explicitamente_sem_timestamps",
                {
                    "vetado": True,
                    "nota_afinidade": 15,
                    "categoria_editorial": "FORA_DO_NICHO",
                    "justificativa_afinidade": "Entrevista sobre livro fora do tema político.",
                },
            ),
            (
                "nota_abaixo_de_85",
                {
                    **base_bloco,
                    "vetado": False,
                    "nota_afinidade": 80,
                    "categoria_editorial": "POLITICA_BRASILIA",
                    "justificativa_afinidade": "Debate morno sem impacto direto.",
                },
            ),
            (
                "fora_do_nicho_com_nota_alta",
                {
                    **base_bloco,
                    "vetado": False,
                    "nota_afinidade": 95,
                    "categoria_editorial": "FORA_DO_NICHO",
                    "justificativa_afinidade": "Cultura e literatura.",
                },
            ),
            (
                "omissao_de_nota_fail_closed",
                {
                    **base_bloco,
                    "categoria_editorial": "POLITICA_BRASILIA",
                },
            ),
        ]

        for nome_cenario, payload in cenarios:
            with self.subTest(cenario=nome_cenario):
                with tempfile.TemporaryDirectory() as tmpdir:
                    tmp = Path(tmpdir)
                    vid = tmp / "20261205_LITe1234567_Livro_teste.mp4"
                    srt = tmp / "20261205_LITe1234567_Livro_teste.srt"
                    vid.write_bytes(b"0")
                    srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nLivro.\n", encoding="utf-8")
                    vetados_file = tmp / "videos_vetados.json"
                    salvos = []

                    fake_resp = SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))
                    fake_client = SimpleNamespace(
                        models=SimpleNamespace(generate_content=lambda **kw: fake_resp)
                    )

                    buf = io.StringIO()
                    with (
                        redirect_stdout(buf),
                        patch.object(curadoria_longos, "TEMP_DIR", tmp),
                        patch.object(curadoria_longos, "OUTPUT_DIR", tmp / "out"),
                        patch.object(curadoria_longos, "_duracao_video_segundos", return_value=1500.0),
                        patch.object(curadoria_longos.manifesto, "carregar", return_value=[]),
                        patch.object(curadoria_longos.manifesto, "salvar", side_effect=lambda x: salvos.append(list(x))),
                        patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", vetados_file),
                        patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", tmp / "longos_inelegiveis.json"),
                        patch.object(curadoria_longos.genai, "Client", return_value=fake_client),
                        patch.object(
                            curadoria_longos.render_longo,
                            "renderizar_video_longo_com_metadados",
                        ) as render_mock,
                        patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
                    ):
                        gerados = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=False)

                    self.assertEqual(gerados, 0)
                    render_mock.assert_not_called()
                    self.assertNotIn("Erro ao processar longo", buf.getvalue())
                    self.assertEqual(salvos, [])
                    self.assertTrue(vetados_file.exists())
                    vetados_data = json.loads(vetados_file.read_text(encoding="utf-8"))
                    self.assertIn("LITe1234567", vetados_data)
                    self.assertEqual(vetados_data["LITe1234567"]["origem"], "curadoria_longos")

    def test_curar_longo_simular_nao_grava_videos_vetados(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vid = tmp / "20261205_SIMu1234567_Livro_sim.mp4"
            srt = tmp / "20261205_SIMu1234567_Livro_sim.srt"
            vid.write_bytes(b"0")
            srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nLivro.\n", encoding="utf-8")
            vetados_file = tmp / "videos_vetados.json"
            payload = {
                "vetado": True,
                "nota_afinidade": 10,
                "categoria_editorial": "FORA_DO_NICHO",
                "justificativa_afinidade": "Literatura.",
            }
            fake_resp = SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))
            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=lambda **kw: fake_resp)
            )

            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(curadoria_longos, "TEMP_DIR", tmp),
                patch.object(curadoria_longos, "HISTORICO_SRT_FILE", tmp / "historico_srt_analisados.txt"),
                patch.object(curadoria_longos, "_duracao_video_segundos", return_value=1500.0),
                patch.object(curadoria_longos.manifesto, "carregar", return_value=[]),
                patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", vetados_file),
                patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", tmp / "longos_inelegiveis.json"),
                patch.object(curadoria_longos.genai, "Client", return_value=fake_client),
                patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            ):
                gerados = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=True)

            self.assertEqual(gerados, 0)
            self.assertNotIn("Erro ao processar longo", buf.getvalue())
            self.assertIn("vetado", buf.getvalue().lower())
            self.assertFalse(vetados_file.exists())

    def test_curar_longo_pula_video_vetado_implicitamente_no_historico_srt_sem_tarefas_no_manifesto(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vid = tmp / "20261205_VETo1234567_Video_reprovado.mp4"
            srt = tmp / "20261205_VETo1234567_Video_reprovado.srt"
            vid.write_bytes(b"0")
            srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nSem afinidade.\n", encoding="utf-8")

            hist_file = tmp / "historico_srt_analisados.txt"
            hist_file.write_text(f"{srt.name}\n", encoding="utf-8")
            vetados_file = tmp / "videos_vetados.json"

            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(curadoria_longos, "TEMP_DIR", tmp),
                patch.object(curadoria_longos, "HISTORICO_SRT_FILE", hist_file),
                patch.object(curadoria_longos.manifesto, "carregar", return_value=[]),
                patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", vetados_file),
                patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", tmp / "longos_inelegiveis.json"),
                patch.object(curadoria_longos, "_duracao_video_segundos", side_effect=AssertionError("Não deveria medir duração")),
                patch.object(curadoria_longos.genai, "Client", side_effect=AssertionError("Não deveria chamar Gemini")),
                patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            ):
                gerados = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=False)

            out_lower = buf.getvalue().lower()
            self.assertEqual(gerados, 0)
            self.assertIn("pulando", out_lower)
            self.assertIn("veto", out_lower)
            self.assertTrue(vetados_file.exists())
            vetados_data = json.loads(vetados_file.read_text(encoding="utf-8"))
            self.assertIn("VETo1234567", vetados_data)
            self.assertEqual(vetados_data["VETo1234567"]["origem"], "analisar_srt_historico")

    def test_curar_longo_nao_bloqueia_video_no_historico_srt_quando_ha_corte_aprovado_no_manifesto(self):
        video_name = "20261205_APRo1234567_Salario_minimo.mp4"
        srt_name = "20261205_APRo1234567_Salario_minimo.srt"
        analisados_srt = {srt_name}

        tarefas_publicado = [
            {
                "id": "APRo1234567_1",
                "video_path": video_name,
                "status": curadoria_longos.manifesto.STATUS_PUBLICADO,
            }
        ]
        tarefas_pendente = [
            {
                "id": "APRo1234567_1",
                "video_path": video_name,
                "status": curadoria_longos.manifesto.STATUS_PENDENTE,
            }
        ]

        self.assertFalse(
            curadoria_longos.video_vetado_sem_cortes_no_historico(
                video_name, tarefas_publicado, analisados_srt
            )
        )
        self.assertFalse(
            curadoria_longos.video_vetado_sem_cortes_no_historico(
                video_name, tarefas_pendente, analisados_srt
            )
        )
        self.assertTrue(
            curadoria_longos.video_vetado_sem_cortes_no_historico(
                video_name, [], analisados_srt
            )
        )
        tarefas_misto = [
            {
                "id": "APRo1234567_1",
                "video_path": video_name,
                "status": curadoria_longos.manifesto.STATUS_DESCARTADO,
            },
            {
                "id": "APRo1234567_2",
                "video_path": video_name,
                "status": curadoria_longos.manifesto.STATUS_PENDENTE,
            },
        ]
        self.assertFalse(curadoria_longos.video_descartado_no_manifesto(video_name, tarefas_misto))

    def test_curar_longo_identifica_video_com_longo_por_chave_video(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vid = tmp / "20261205_LONg1234567_Outro_nome.mp4"
            srt = tmp / "20261205_LONg1234567_Outro_nome.srt"
            vid.write_bytes(b"0")
            srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nDebate.\n", encoding="utf-8")

            tarefas = [
                {
                    "id": "longo_LONg1234567_1",
                    "tipo": "longo",
                    "video_path": "temp/20261205_LONg1234567_Outro_nome.mp4",
                    "status": curadoria_longos.manifesto.STATUS_PUBLICADO,
                }
            ]

            buf = io.StringIO()
            with (
                redirect_stdout(buf),
                patch.object(curadoria_longos, "TEMP_DIR", tmp),
                patch.object(curadoria_longos, "HISTORICO_SRT_FILE", tmp / "historico_srt_analisados.txt"),
                patch.object(curadoria_longos.manifesto, "carregar", return_value=tarefas),
                patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", tmp / "videos_vetados.json"),
                patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", tmp / "longos_inelegiveis.json"),
                patch.object(curadoria_longos, "_duracao_video_segundos", side_effect=AssertionError("Não deveria medir duração")),
                patch.object(curadoria_longos.genai, "Client", side_effect=AssertionError("Não deveria chamar Gemini")),
                patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            ):
                gerados = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=False)

            self.assertEqual(gerados, 0)
            self.assertIn("já possuem longo: 1", buf.getvalue().lower())

    def test_preparar_inicio_e_gancho_longo_pula_saudacao_e_valida_teaser(self):
        srt_txt = (
            "1\n00:00:00,000 --> 00:00:05,000\n"
            "Oi gente, tudo bem? Começando mais um vídeo.\n\n"
            "2\n00:00:05,000 --> 00:00:18,000\n"
            "O fim da escala 6x1 já está na Constituição e muda suas folgas.\n\n"
            "3\n00:02:00,000 --> 00:02:10,000\n"
            "O salário não pode ser reduzido e a hora extra sobe de valor.\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            srt_p = Path(tmpdir) / "teste.srt"
            srt_p.write_text(srt_txt, encoding="utf-8")

            ini, g_ini, g_fim = curadoria_longos._preparar_inicio_e_gancho_longo(
                srt_p,
                0.0,
                600.0,
                {
                    "gancho_start_hhmmss": "00:02:00",
                    "gancho_end_hhmmss": "00:02:10",
                },
            )
            self.assertEqual(ini, 5.0)
            self.assertEqual(g_ini, 120.0)
            self.assertEqual(g_fim, 130.0)

            # Se gancho apontar para saudação ou início próximo demais (<20s), cai no fallback None
            ini2, g_ini2, g_fim2 = curadoria_longos._preparar_inicio_e_gancho_longo(
                srt_p,
                0.0,
                600.0,
                {
                    "gancho_start_hhmmss": "00:00:00",
                    "gancho_end_hhmmss": "00:00:10",
                },
            )
            self.assertEqual(ini2, 5.0)
            self.assertIsNone(g_ini2)
            self.assertIsNone(g_fim2)

    def test_curar_longo_persiste_inelegivel_curto_e_pula_ffprobe_na_proxima_execucao(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vid = tmp / "20261205_CURt1234567_Video_curto.mp4"
            srt = tmp / "20261205_CURt1234567_Video_curto.srt"
            vid.write_bytes(b"0")
            srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nCurto.\n", encoding="utf-8")
            inelegiveis_file = tmp / "longos_inelegiveis.json"
            fake_client = SimpleNamespace(
                models=SimpleNamespace(
                    generate_content=lambda **kw: (_ for _ in ()).throw(
                        AssertionError("Não deveria chamar Gemini")
                    )
                )
            )

            buf1 = io.StringIO()
            with (
                redirect_stdout(buf1),
                patch.object(curadoria_longos, "TEMP_DIR", tmp),
                patch.object(curadoria_longos, "HISTORICO_SRT_FILE", tmp / "historico_srt_analisados.txt"),
                patch.object(curadoria_longos, "_duracao_video_segundos", return_value=169.0),
                patch.object(curadoria_longos.manifesto, "carregar", return_value=[]),
                patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", tmp / "videos_vetados.json"),
                patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", inelegiveis_file),
                patch.object(curadoria_longos.genai, "Client", return_value=fake_client),
                patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            ):
                gerados1 = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=False)

            self.assertEqual(gerados1, 0)
            self.assertTrue(inelegiveis_file.exists())
            dados = json.loads(inelegiveis_file.read_text(encoding="utf-8"))
            self.assertIn("CURt1234567", dados)
            self.assertEqual(dados["CURt1234567"]["status"], curadoria_longos.manifesto.STATUS_LONGO_INELEGIVEL_CURTO)
            self.assertEqual(dados["CURt1234567"]["duracao_seg"], 169)
            self.assertEqual(dados["CURt1234567"]["duracao_minima_seg"], curadoria_longos.DURACAO_MINIMA_LONGO_SEG)
            self.assertEqual(dados["CURt1234567"]["origem"], "curadoria_longos")

            buf2 = io.StringIO()
            with (
                redirect_stdout(buf2),
                patch.object(curadoria_longos, "TEMP_DIR", tmp),
                patch.object(curadoria_longos, "HISTORICO_SRT_FILE", tmp / "historico_srt_analisados.txt"),
                patch.object(curadoria_longos, "_duracao_video_segundos", side_effect=AssertionError("Não deveria medir duração")),
                patch.object(curadoria_longos.manifesto, "carregar", return_value=[]),
                patch.object(curadoria_longos.manifesto, "VIDEOS_VETADOS_FILE", tmp / "videos_vetados.json"),
                patch.object(curadoria_longos.manifesto, "LONGOS_INELEGIVEIS_FILE", inelegiveis_file),
                patch.object(curadoria_longos.genai, "Client", side_effect=AssertionError("Não deveria chamar Gemini")),
                patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            ):
                gerados2 = curadoria_longos.curar_e_renderizar_longo(limite=1, simular=False)

            self.assertEqual(gerados2, 0)
            self.assertIn("inelegível", buf2.getvalue().lower())


if __name__ == "__main__":
    unittest.main()
