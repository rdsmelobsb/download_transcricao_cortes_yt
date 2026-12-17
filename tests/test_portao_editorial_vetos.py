import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import analisar_srt
import limpeza
import manifesto


class TestPortaoEditorialVetos(unittest.TestCase):
    def test_registrar_consultar_e_remover_video_vetado_por_chave_estavel(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            vetados_file = Path(tmpdir) / "videos_vetados.json"
            with patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file):
                self.assertEqual(manifesto.carregar_videos_vetados(), {})

                vetados_file.write_text("   \n", encoding="utf-8")
                self.assertEqual(manifesto.carregar_videos_vetados(), {})

                registro = manifesto.registrar_video_vetado(
                    "20261205_SLPsUhsl1JM_Regina_Dalcastagne.mp4",
                    motivo="Literatura fora do nicho",
                    origem="analisar_srt",
                    nota_afinidade=20,
                    categoria_editorial="FORA_DO_NICHO",
                )
                self.assertEqual(registro["video_id"], "SLPsUhsl1JM")
                self.assertEqual(registro["origem"], "analisar_srt")
                self.assertEqual(registro["nota_afinidade"], 20)
                self.assertEqual(registro["categoria_editorial"], "FORA_DO_NICHO")
                self.assertTrue(registro["vetado_em"])

                encontrado = manifesto.video_esta_vetado(
                    "20261205_SLPsUhsl1JM_Regina_Dalcastagne.srt"
                )
                self.assertIsNotNone(encontrado)
                assert encontrado is not None
                self.assertEqual(encontrado["motivo"], "Literatura fora do nicho")

                removido = manifesto.remover_video_vetado(
                    "20261205_SLPsUhsl1JM_Regina_Dalcastagne.srt"
                )
                self.assertTrue(removido)
                self.assertIsNone(
                    manifesto.video_esta_vetado(
                        "20261205_SLPsUhsl1JM_Regina_Dalcastagne.mp4"
                    )
                )
                self.assertFalse(
                    manifesto.remover_video_vetado(
                        "20261205_SLPsUhsl1JM_Regina_Dalcastagne.mp4"
                    )
                )

                vetados_file.write_text("[]", encoding="utf-8")
                with self.assertRaises(ValueError):
                    manifesto.carregar_videos_vetados()

    def _executar_analisar_srt_main(
        self,
        tmp: Path,
        srt_name: str,
        payload: list[dict] | dict,
        argv_extra: list[str] | None = None,
        srt_conteudo: str | None = None,
    ) -> tuple[int, str, Path, Path, Path]:
        temp_dir = tmp / "temp"
        out_dir = tmp / "cortes_prontos"
        temp_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)

        srt_path = temp_dir / srt_name
        srt_path.write_text(
            srt_conteudo
            or "1\n00:00:10,000 --> 00:01:25,000\nTrecho de teste para análise.\n",
            encoding="utf-8",
        )
        historico_file = tmp / "historico_srt_analisados.txt"
        manifesto_file = temp_dir / "tarefas_corte.json"
        vetados_file = temp_dir / "videos_vetados.json"
        kit_file = out_dir / "kit_publicacao.md"

        fake_resp = SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))
        fake_model = SimpleNamespace(generate_content=lambda prompt: fake_resp)
        argv = ["analisar_srt.py"] + (argv_extra or ["--novos", "--max-cortes", "2"])

        buf = io.StringIO()
        exit_code = 0
        with (
            redirect_stdout(buf),
            patch.object(analisar_srt, "TEMP_DIR", temp_dir),
            patch.object(analisar_srt, "OUTPUT_DIR", out_dir),
            patch.object(analisar_srt, "KIT_PUBLICACAO_MD_FILE", kit_file),
            patch.object(analisar_srt, "HISTORICO_SRT_FILE", historico_file),
            patch.object(manifesto, "TEMP_DIR", temp_dir),
            patch.object(manifesto, "MANIFESTO_FILE", manifesto_file),
            patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file),
            patch.object(analisar_srt, "configurar_api_gemini"),
            patch.object(analisar_srt.genai, "GenerativeModel", return_value=fake_model),
            patch.object(sys, "argv", argv),
        ):
            try:
                analisar_srt.main()
            except SystemExit as exc:
                exit_code = int(exc.code) if isinstance(exc.code, int) else 0

        return exit_code, buf.getvalue(), manifesto_file, vetados_file, historico_file

    def test_analisar_srt_registra_veto_quando_gemini_retorna_lista_vazia(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            srt_name = "20261205_SLPsUhsl1JM_Regina_Dalcastagne_fala_do_seu_livro.srt"
            code, _, _, vetados_file, historico_file = self._executar_analisar_srt_main(
                tmp, srt_name, payload=[]
            )

            self.assertEqual(code, 0)
            self.assertIn(srt_name, historico_file.read_text(encoding="utf-8"))
            with patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file):
                veto = manifesto.video_esta_vetado(srt_name)
                self.assertIsNotNone(veto)
                assert veto is not None
                self.assertEqual(veto["origem"], "analisar_srt")
                self.assertEqual(veto["categoria_editorial"], "FORA_DO_NICHO")

    def test_analisar_srt_registra_veto_quando_todos_os_cortes_sao_descartados(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            srt_name = "20261205_FRaco123456_Pauta_morna.srt"
            payload = [
                {
                    "ordem": 1,
                    "horario_sugerido": "11:30",
                    "nota_afinidade": 65,
                    "categoria_editorial": "POLITICA_BRASILIA",
                    "justificativa_afinidade": "Sessão burocrática sem impacto.",
                    "nome": "Sessao Burocratica",
                    "title": "Comissão lê ata da sessão anterior",
                    "start": 10.0,
                    "end": 80.0,
                    "titulo_capa": "NO SENADO: 'LEITURA DE ATA'",
                    "texto_publicacao": "Resumo.",
                    "hashtags": "#PolíticaDireta #Senado #Brasília #Política #Brasil",
                }
            ]
            code, _, manifesto_file, vetados_file, _ = self._executar_analisar_srt_main(
                tmp, srt_name, payload=payload
            )

            self.assertEqual(code, 0)
            tarefas = json.loads(manifesto_file.read_text(encoding="utf-8"))
            self.assertEqual(len(tarefas), 1)
            self.assertEqual(tarefas[0]["status"], manifesto.STATUS_DESCARTADO)
            with patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file):
                veto = manifesto.video_esta_vetado(srt_name)
                self.assertIsNotNone(veto)
                assert veto is not None
                self.assertEqual(veto["nota_afinidade"], 65)

    def test_analisar_srt_remove_veto_previo_quando_reanalise_aprova_corte(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            temp_dir = tmp / "temp"
            temp_dir.mkdir(parents=True, exist_ok=True)
            vetados_file = temp_dir / "videos_vetados.json"
            srt_name = "20261205_REav1234567_Salario_minimo.srt"

            with patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file):
                manifesto.registrar_video_vetado(
                    srt_name,
                    motivo="Veto anterior",
                    origem="analisar_srt",
                    nota_afinidade=0,
                    categoria_editorial="FORA_DO_NICHO",
                )
                self.assertIsNotNone(manifesto.video_esta_vetado(srt_name))

            payload = [
                {
                    "ordem": 1,
                    "horario_sugerido": "11:30",
                    "nota_afinidade": 92,
                    "categoria_editorial": "ECONOMIA_BOLSO",
                    "justificativa_afinidade": "Impacto direto no salário.",
                    "nome": "Salario Minimo Aprovado",
                    "title": "Senado aprova novo reajuste do salário mínimo",
                    "start": 10.0,
                    "end": 85.0,
                    "titulo_capa": "NO SEU BOLSO: 'NOVO PISO!'",
                    "texto_publicacao": "Resumo forte.\n\nCitação.\n\nFecho.\n\nComente!",
                    "hashtags": "#PolíticaDireta #Salário #Economia #Senado #Brasil",
                }
            ]
            code, _, manifesto_file, vetados_file, _ = self._executar_analisar_srt_main(
                tmp, srt_name, payload=payload, argv_extra=[srt_name]
            )

            self.assertEqual(code, 0)
            tarefas = json.loads(manifesto_file.read_text(encoding="utf-8"))
            self.assertEqual(len(tarefas), 1)
            self.assertEqual(tarefas[0]["status"], manifesto.STATUS_PENDENTE)
            with patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file):
                self.assertIsNone(manifesto.video_esta_vetado(srt_name))

    def test_limpeza_temporarios_preserva_videos_vetados_json(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vetados_file = tmp / "videos_vetados.json"
            conteudo_original = '{"SLPsUhsl1JM": {"video_id": "SLPsUhsl1JM"}}'
            vetados_file.write_text(conteudo_original, encoding="utf-8")
            sobra = tmp / "gancho_tmp.mp4"
            sobra.write_bytes(b"temp")

            res = limpeza.limpar_temporarios_internos(temp_dir=tmp, ignorar_lock=True)

            self.assertEqual(res["removidos"], 1)
            self.assertFalse(sobra.exists())
            self.assertTrue(vetados_file.exists())
            self.assertEqual(vetados_file.read_text(encoding="utf-8"), conteudo_original)

    def test_analisar_srt_registra_e_loga_veto_estruturado(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            srt_name = "20261205_AUto1234567_Autocuidado_rotina.srt"
            payload = {
                "vetado": True,
                "nota_afinidade": 28,
                "categoria_editorial": "FORA_DO_NICHO",
                "motivo_veto": "Autocuidado sem pauta legislativa.",
                "cortes": [],
            }
            code, stdout, _, vetados_file, historico_file = self._executar_analisar_srt_main(
                tmp, srt_name, payload=payload
            )

            self.assertEqual(code, 0)
            self.assertIn("28/100", stdout)
            self.assertIn("FORA_DO_NICHO", stdout)
            self.assertIn("Autocuidado sem pauta legislativa.", stdout)
            self.assertIn(srt_name, historico_file.read_text(encoding="utf-8"))
            with patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file):
                veto = manifesto.video_esta_vetado(srt_name)
                self.assertIsNotNone(veto)
                assert veto is not None
                self.assertEqual(veto["nota_afinidade"], 28)
                self.assertEqual(veto["categoria_editorial"], "FORA_DO_NICHO")
                self.assertEqual(veto["motivo"], "Autocuidado sem pauta legislativa.")

    def test_analisar_srt_loga_resumo_quando_todos_os_cortes_sao_descartados(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            srt_name = "20261205_FRaco654321_Pauta_morna_log.srt"
            payload = [
                {
                    "ordem": 1,
                    "horario_sugerido": "11:30",
                    "nota_afinidade": 65,
                    "categoria_editorial": "POLITICA_BRASILIA",
                    "justificativa_afinidade": "Sessão burocrática sem impacto.",
                    "nome": "Sessao Burocratica",
                    "title": "Comissão lê ata da sessão anterior",
                    "start": 10.0,
                    "end": 80.0,
                    "titulo_capa": "NO SENADO: 'LEITURA DE ATA'",
                    "texto_publicacao": "Resumo.",
                    "hashtags": "#PolíticaDireta #Senado #Brasília #Política #Brasil",
                }
            ]
            code, stdout, _, _, _ = self._executar_analisar_srt_main(
                tmp, srt_name, payload=payload
            )

            self.assertEqual(code, 0)
            self.assertIn("65/100", stdout)
            self.assertIn("POLITICA_BRASILIA", stdout)
            self.assertIn("Sessão burocrática sem impacto.", stdout)
            self.assertIn(
                "Todos os cortes ficaram abaixo da régua editorial (afinidade 65/100 | POLITICA_BRASILIA)",
                stdout,
            )

    def test_resumir_veto_editorial_cobre_info_veto_e_fallbacks(self):
        res_vazio = analisar_srt.resumir_veto_editorial(
            [],
            info_veto={
                "vetado": True,
                "nota_afinidade": 150,
                "categoria_editorial": "CATEGORIA_INVALIDA",
                "motivo_veto": "Fora do escopo editorial.",
            },
        )
        self.assertEqual(res_vazio["nota_afinidade"], 100)
        self.assertEqual(res_vazio["categoria_editorial"], "FORA_DO_NICHO")
        self.assertEqual(res_vazio["motivo"], "Fora do escopo editorial.")

        res_legado = analisar_srt.resumir_veto_editorial([], info_veto=None)
        self.assertEqual(res_legado["nota_afinidade"], 0)
        self.assertEqual(res_legado["categoria_editorial"], "FORA_DO_NICHO")
        self.assertIn("vetado integralmente", res_legado["motivo"])

    def test_prompt_politica_direta_cobre_reforma_tributaria_jabutis_e_eleicoes_big_techs(self):
        texto = Path("prompts/politica_direta.md").read_text(encoding="utf-8")
        self.assertIn("IBS", texto)
        self.assertIn("CBS", texto)
        self.assertIn("jabutis", texto.lower())
        self.assertIn("Big Techs", texto)
        self.assertIn("propagandas eleitorais", texto)
        self.assertIn('"vetado": true', texto)

    def test_prompt_politica_direta_exige_piso_minimo_40s_e_proibe_notas_relampago(self):
        texto = Path("prompts/politica_direta.md").read_text(encoding="utf-8")
        self.assertIn("40 segundos", texto)
        self.assertIn("notas-relâmpago", texto.lower())

    def test_analisar_srt_descarta_corte_curto_abaixo_de_40s_sem_vetar_video(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            srt_name = "20261205_DUracao1234_Nota_relampago.srt"
            srt_conteudo = (
                "1\n00:00:10,000 --> 00:01:10,700\n"
                "Novo programa garante desconto real na conta de luz.\n\n"
                "2\n00:01:10,700 --> 00:01:34,100\n"
                "Nota rápida sobre o calendário da sessão.\n"
            )
            payload = [
                {
                    "ordem": 1,
                    "horario_sugerido": "11:30",
                    "nota_afinidade": 95,
                    "categoria_editorial": "ECONOMIA_BOLSO",
                    "justificativa_afinidade": "Impacto direto na conta de luz.",
                    "nome": "Desconto Conta De Luz",
                    "title": "Conta de luz terá desconto para baixa renda",
                    "start": 10.0,
                    "end": 70.7,
                    "titulo_capa": "NO SEU BOLSO: 'DESCONTO NA LUZ!'",
                    "texto_publicacao": "Resumo.\n\nCitação.\n\nFecho.\n\nComente!",
                    "hashtags": "#PolíticaDireta #Energia #Economia #Brasil #Cidadão",
                },
                {
                    "ordem": 2,
                    "horario_sugerido": "17:30",
                    "nota_afinidade": 92,
                    "categoria_editorial": "UTILIDADE_PUBLICA",
                    "justificativa_afinidade": "Aviso de calendário.",
                    "nome": "Nota Relampago Sessao",
                    "title": "Calendário da sessão desta semana",
                    "start": 70.7,
                    "end": 94.1,
                    "titulo_capa": "ATENÇÃO: 'SESSÃO HOJE'",
                    "texto_publicacao": "Nota curta.\n\nCitação.\n\nFecho.\n\nComente!",
                    "hashtags": "#PolíticaDireta #Senado #Brasília #Política #Brasil",
                },
            ]

            code, stdout, manifesto_file, vetados_file, _ = self._executar_analisar_srt_main(
                tmp, srt_name, payload=payload, srt_conteudo=srt_conteudo
            )

            self.assertEqual(code, 0)
            self.assertEqual(analisar_srt.DURACAO_MINIMA_CORTE_SEG, 40.0)
            tarefas = json.loads(manifesto_file.read_text(encoding="utf-8"))
            self.assertEqual(len(tarefas), 2)
            por_ordem = {t["ordem"]: t for t in tarefas}
            self.assertEqual(por_ordem[1]["status"], manifesto.STATUS_PENDENTE)
            self.assertEqual(por_ordem[2]["status"], manifesto.STATUS_DESCARTADO)
            self.assertIn("Duração insuficiente (23.4s < mínimo de 40s)", por_ordem[2]["justificativa_afinidade"])
            self.assertIn("Aviso de calendário.", por_ordem[2]["justificativa_afinidade"])
            self.assertIn("Descartado", stdout)
            self.assertIn("23.4s", stdout)
            with patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file):
                self.assertIsNone(manifesto.video_esta_vetado(srt_name))

    def test_analisar_srt_respeita_min_duracao_configuravel_cli_e_funcao(self):
        srt_conteudo = (
            "1\n00:00:10,000 --> 00:00:46,000\n"
            "Projeto redefine regras do fundo eleitoral no Congresso.\n"
        )
        payload = [
            {
                "ordem": 1,
                "horario_sugerido": "11:30",
                "nota_afinidade": 91,
                "categoria_editorial": "POLITICA_BRASILIA",
                "justificativa_afinidade": "Debate direto sobre fundo eleitoral.",
                "nome": "Fundo Eleitoral Congresso",
                "title": "Fundo eleitoral ganha novas regras no Congresso",
                "start": 10.0,
                "end": 46.0,
                "titulo_capa": "BRASÍLIA: 'NOVAS REGRAS!'",
                "texto_publicacao": "Resumo.\n\nCitação.\n\nFecho.\n\nComente!",
                "hashtags": "#PolíticaDireta #Congresso #Brasília #Política #Brasil",
            }
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            srt_name = "20261205_CLIdur12345_Fundo_eleitoral.srt"
            code, _, manifesto_file, vetados_file, _ = self._executar_analisar_srt_main(
                tmp,
                srt_name,
                payload=payload,
                argv_extra=["--novos", "--max-cortes", "2", "--min-duracao", "35"],
                srt_conteudo=srt_conteudo,
            )
            self.assertEqual(code, 0)
            tarefas = json.loads(manifesto_file.read_text(encoding="utf-8"))
            self.assertEqual(len(tarefas), 1)
            self.assertEqual(tarefas[0]["status"], manifesto.STATUS_PENDENTE)
            with patch.object(manifesto, "VIDEOS_VETADOS_FILE", vetados_file):
                self.assertIsNone(manifesto.video_esta_vetado(srt_name))

        fake_resp = SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))
        fake_model = SimpleNamespace(generate_content=lambda prompt: fake_resp)
        with tempfile.TemporaryDirectory() as tmpdir:
            srt_path = Path(tmpdir) / "20261205_FNdur12345_Fundo_eleitoral.srt"
            srt_path.write_text(srt_conteudo, encoding="utf-8")
            with patch.object(analisar_srt.genai, "GenerativeModel", return_value=fake_model):
                cortes_38 = analisar_srt.analisar_srt_com_gemini(srt_path, min_duracao=38.0)
                cortes_20 = analisar_srt.analisar_srt_com_gemini(srt_path, min_duracao=20.0)
            self.assertEqual(cortes_38[0]["status"], manifesto.STATUS_DESCARTADO)
            self.assertEqual(cortes_20[0]["status"], manifesto.STATUS_PENDENTE)


if __name__ == "__main__":
    unittest.main()
