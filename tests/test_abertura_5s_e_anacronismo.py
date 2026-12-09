import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import analisar_srt
import manifesto
import otimizador_youtube_ptbr as opt
import validador_packaging as vp


class TestAbertura5sEAnacronismo(unittest.TestCase):
    def test_snap_fronteira_srt_corrige_meio_de_palavra_e_conector(self):
        srt = (
            "1\n00:01:47,120 --> 00:01:52,520\n"
            "Semana de esforço concentrado no plenário da Câmara dos Deputados.\n\n"
            "2\n00:01:52,520 --> 00:02:01,040\n"
            "Até o recesso parlamentar haverá votação de projetos.\n\n"
            "3\n00:02:01,040 --> 00:02:12,000\n"
            "As Big Techs passam a ter regras rígidas de concorrência no Brasil.\n\n"
            "4\n00:02:12,000 --> 00:03:20,000\n"
            "O texto aprovado segue agora para análise do Senado Federal.\n"
        )
        segs = opt.parse_srt_segmentos(srt)
        self.assertEqual(len(segs), 4)

        # 110.04s cai dentro de [107.12, 112.52] ("concentrado") -> deve avançar para frase limpa
        novo_s, novo_e, alt = opt.ajustar_limites_para_srt(110.04, 200.0, segs, duracao_min=40.0)
        self.assertTrue(alt)
        self.assertEqual(novo_s, 112.52)
        self.assertEqual(novo_e, 200.0)

    def test_validar_abertura_corte_srt_detecta_conectores_saudacao_e_atraso(self):
        srt = (
            "1\n00:00:00,000 --> 00:00:06,000\n"
            "Oi gente, tudo bem com vocês hoje?\n\n"
            "2\n00:00:06,000 --> 00:00:12,000\n"
            "Outra proposta que rendeu debate no plenário foi aprovada.\n\n"
            "3\n00:00:12,000 --> 00:00:19,000\n"
            "Porque afinal de contas o salário não pode mudar.\n\n"
            "4\n00:00:19,000 --> 00:00:26,000\n"
            "Semana de esforço concentrado até o recesso parlamentar.\n\n"
            "5\n00:00:26,000 --> 00:00:35,000\n"
            "O passe livre no ENEM garante transporte gratuito para estudantes de baixa renda.\n"
        )
        segs = opt.parse_srt_segmentos(srt)

        r_saud = opt.validar_abertura_corte_srt(0.0, "Fim da Escala 6x1", segs)
        self.assertLess(r_saud["score"], 80)
        self.assertIn("saudacao-inicial", {c for c, _ in r_saud["alertas"]})

        r_con = opt.validar_abertura_corte_srt(6.0, "Passe livre no ENEM", segs)
        self.assertLess(r_con["score"], 80)
        self.assertIn("conector-burocratico", {c for c, _ in r_con["alertas"]})

        r_meio = opt.validar_abertura_corte_srt(12.0, "Novo cálculo da hora extra", segs)
        self.assertLess(r_meio["score"], 80)
        self.assertIn("meio-frase", {c for c, _ in r_meio["alertas"]})

        r_tardio = opt.validar_abertura_corte_srt(19.0, "Big Techs têm nova regra", segs)
        self.assertLess(r_tardio["score"], 80)
        self.assertIn("assunto-tardio", {c for c, _ in r_tardio["alertas"]})

        r_bom = opt.validar_abertura_corte_srt(26.0, "Passe livre no ENEM garante transporte grátis", segs)
        self.assertTrue(r_bom["ok"])
        self.assertGreaterEqual(r_bom["score"], 80)

    def test_detectar_datas_anacronicas_flagra_erro_stt_sem_falso_positivo_historico(self):
        alerta_titulo = vp.detectar_datas_anacronicas(
            "IMPOSTO SELETIVO: Não há aumento generalizado de impostos em 2017",
            ano_referencia=2026,
        )
        self.assertTrue(alerta_titulo)

        alerta_texto = vp.detectar_datas_anacronicas(
            "O novo Imposto Seletivo funcionará a partir de 2017 no Brasil.",
            ano_referencia=2026,
        )
        self.assertTrue(alerta_texto)

        historico = vp.detectar_datas_anacronicas(
            "A reforma trabalhista aprovada em 2017 alterou regras da CLT.",
            ano_referencia=2026,
        )
        self.assertEqual(historico, [])

    def test_analisar_srt_refina_abertura_5s_titulo_mobile_e_anacronismo(self):
        # Segmento 1 é preâmbulo sem o tema do título ("assunto-tardio"), forçando refinamento via Gemini
        srt_conteudo = (
            "1\n00:00:00,000 --> 00:00:09,000\n"
            "Os parlamentares discutiram diversos pontos relevantes durante a manhã de hoje.\n\n"
            "2\n00:00:09,000 --> 00:00:18,000\n"
            "Em 2017, a cobrança do Imposto Seletivo terá referência no IPI sem aumento geral.\n\n"
            "3\n00:00:18,000 --> 00:01:05,000\n"
            "O consumidor não precisa antecipar compras por medo de aumento de impostos.\n"
        )
        resposta_inicial = [
            {
                "ordem": 1,
                "horario_sugerido": "11:30",
                "nota_afinidade": 95,
                "categoria_editorial": "ECONOMIA_BOLSO",
                "justificativa_afinidade": "Impacto direto no bolso.",
                "nome": "Imposto Seletivo Sem Aumento",
                "title": "Câmara aprova projeto sobre Imposto Seletivo em 2017 para consumidores",
                "start": 0.0,
                "end": 65.0,
                "titulo_capa": "BOLSO DO CIDADÃO: 'SEM PÂNICO!'",
                "texto_publicacao": "O novo Imposto Seletivo funcionará a partir de 2017 sem aumento geral.",
                "hashtags": "#PolíticaDireta #ImpostoSeletivo #Economia #Brasil #Senado",
                "resumo_topo_seo": "Novo Imposto Seletivo em 2017 mantém alíquota do IPI.",
                "queries_busca": ["imposto seletivo 2027", "imposto seletivo ipi", "aumento imposto"],
                "tags_seo": ["imposto seletivo", "reforma tributária", "ipi", "senado"],
            }
        ]
        resposta_abertura = [{"indice": 0, "start": 9.0}]
        resposta_packaging = [
            {
                "indice": 0,
                "title": "Imposto Seletivo em 2027: não haverá aumento?",
                "titulo_capa": "BOLSO DO CIDADÃO: 'SEM PÂNICO!'",
                "resumo_topo_seo": "Novo Imposto Seletivo em 2027 mantém alíquota do IPI.",
                "texto_publicacao": "O novo Imposto Seletivo funcionará a partir de 2027 sem aumento geral.",
            }
        ]

        respostas = iter([
            SimpleNamespace(text=json.dumps(resposta_inicial, ensure_ascii=False)),
            SimpleNamespace(text=json.dumps(resposta_abertura, ensure_ascii=False)),
            SimpleNamespace(text=json.dumps(resposta_packaging, ensure_ascii=False)),
        ])
        fake_model = SimpleNamespace(generate_content=lambda prompt: next(respostas))

        with tempfile.TemporaryDirectory() as tmpdir:
            srt_path = Path(tmpdir) / "20261130_hpLExUNxpvU_imposto.srt"
            srt_path.write_text(srt_conteudo, encoding="utf-8")
            with patch.object(analisar_srt.genai, "GenerativeModel", return_value=fake_model):
                cortes = analisar_srt.analisar_srt_com_gemini(srt_path)

        self.assertEqual(len(cortes), 1)
        c = cortes[0]
        self.assertEqual(c["start"], 9.0)
        self.assertGreaterEqual(c["abertura_score"], 80)
        self.assertLessEqual(len(c["title"]), vp.DESKTOP_IDEAL)
        self.assertNotIn("2017", c["title"])
        self.assertIn("2027", c["title"])
        self.assertIn("2027", c["texto_publicacao"])

        novas, _ = manifesto.substituir_cortes_do_video([], "20261130_hpLExUNxpvU_imposto.mp4", cortes)
        self.assertEqual(novas[0]["abertura_score"], c["abertura_score"])


if __name__ == "__main__":
    unittest.main()
