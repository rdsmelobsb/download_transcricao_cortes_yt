import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import agendador
import publicar_youtube
import reagendador_youtube


class TestAlocadorSlotsYoutube(unittest.TestCase):
    def _agora_base(self) -> datetime:
        return datetime(2026, 12, 5, 17, 3, 0)

    def _criar_manifesto_cenario_colisao(self):
        # Slots já agendados antes da reorganização: 06/12 20:00, 07/12 08:30, 07/12 11:30..08/12 08:30
        tarefas = [
            {
                "id": "longo_PP86IvXywUc_1",
                "tipo": "longo",
                "status": "publicado",
                "youtube_video_id": "_k5o7eiKmVw",
                "agendado_para_brt": "2026-12-06 20:00",
                "agendado_para_utc": "2026-12-06T23:00:00Z",
                "nota_afinidade": 80,
                "packaging_score": 70,
                "criado_em": "2026-12-02T10:00:00",
                "title": "Ponte Brasil-Bolívia",
                "video_path": "vid_ponte.mp4",
            },
            {
                "id": "longo_bi7w2leW6rI_1",
                "tipo": "longo",
                "status": "publicado",
                "youtube_video_id": "L04eOlpgkCI",
                "agendado_para_brt": "2026-12-07 08:30",
                "agendado_para_utc": "2026-12-07T11:30:00Z",
                "nota_afinidade": 80,
                "packaging_score": 70,
                "criado_em": "2026-12-02T10:00:00",
                "title": "Lula no MEC",
                "video_path": "vid_mec.mp4",
            },
            {
                "id": "existente_08_0830",
                "tipo": "short",
                "status": "publicado",
                "youtube_video_id": "vid_0830",
                "agendado_para_brt": "2026-12-08 08:30",
                "agendado_para_utc": "2026-12-08T11:30:00Z",
                "nota_afinidade": 95,
                "packaging_score": 95,
                "criado_em": "2026-12-05T08:00:00",
                "title": "LULA dispara no Mercosul",
                "video_path": "vid_mercosul.mp4",
            },
        ]
        # Preenche os demais slots de 06/12 e 07/12 para que 08/12 11:30 e 14:30 sejam os próximos livres
        slots_preenchidos = [
            ("2026-12-05 20:00", "f1"),
            ("2026-12-05 22:30", "f2"),
            ("2026-12-06 08:30", "f3"),
            ("2026-12-06 11:30", "f4"),
            ("2026-12-06 14:30", "f5"),
            ("2026-12-06 17:30", "f6"),
            ("2026-12-06 22:30", "f7"),
            ("2026-12-07 11:30", "f8"),
            ("2026-12-07 14:30", "f9"),
            ("2026-12-07 17:30", "f10"),
            ("2026-12-07 20:00", "f11"),
            ("2026-12-07 22:30", "f12"),
        ]
        for dt_brt, idx in slots_preenchidos:
            tarefas.append(
                {
                    "id": f"fill_{idx}",
                    "tipo": "short",
                    "status": "publicado",
                    "youtube_video_id": f"yt_{idx}",
                    "agendado_para_brt": dt_brt,
                    "agendado_para_utc": agendador.brt_para_utc_iso(
                        datetime.strptime(dt_brt, "%Y-%m-%d %H:%M")
                    ),
                    "nota_afinidade": 95,
                    "packaging_score": 95,
                    "criado_em": "2026-12-05T10:00:00",
                    "title": f"LULA e Janones ao vivo {idx}",
                    "video_path": f"v_{idx}.mp4",
                }
            )

        novos = [
            {
                "id": "wK9j7D8b1GU_2",
                "tipo": "short",
                "status": "renderizado",
                "nota_afinidade": 98,
                "packaging_score": 95,
                "criado_em": "2026-12-05T16:30:00",
                "title": "LULA critica acordos separados ao vivo",
                "video_path": "vid_novo1.mp4",
            },
            {
                "id": "tx3-2mbZGWg_2",
                "tipo": "short",
                "status": "renderizado",
                "nota_afinidade": 95,
                "packaging_score": 95,
                "criado_em": "2026-12-05T16:30:00",
                "title": "Câmara aprova regulação urgente com Janones",
                "video_path": "vid_novo2.mp4",
            },
            {
                "id": "JgZIN_Nz2vM_3",
                "tipo": "short",
                "status": "renderizado",
                "nota_afinidade": 85,
                "packaging_score": 85,
                "criado_em": "2026-12-05T12:00:00",
                "title": "Senado encaminha propostas",
                "video_path": "vid_novo3.mp4",
            },
        ]
        return tarefas + novos, novos

    def test_reorganizar_e_planejar_ocupam_slots_nobres_e_evitam_colisao_com_postergados(self):
        agora = self._agora_base()
        tarefas, novos = self._criar_manifesto_cenario_colisao()
        mock_yt = MagicMock()
        updates_api = []

        def fake_update(youtube, video_id, novo_iso_utc):
            updates_api.append((video_id, novo_iso_utc))
            return True

        salvos_manifesto = {}

        def fake_atualizar_campos(updates):
            salvos_manifesto.update(updates)
            return len(updates)

        with (
            patch.object(reagendador_youtube, "atualizar_horario_youtube", side_effect=fake_update),
            patch.object(reagendador_youtube.manifesto, "atualizar_campos", side_effect=fake_atualizar_campos),
        ):
            remanejamentos = reagendador_youtube.reorganizar_grade_youtube(
                tarefas_manifesto=tarefas,
                cortes_novos_renderizados=novos,
                youtube=mock_yt,
                simular=False,
                agora=agora,
                por_dia=6,
            )

        self.assertEqual(len(remanejamentos), 2)
        slots_reservados = {
            r["corte_novo"]["id"]: r["slot_alvo_brt"]
            for r in remanejamentos
            if r.get("executado")
        }
        slots_ocupados_extra = [
            r["novo_slot_antigo_brt"]
            for r in remanejamentos
            if r.get("executado") and r.get("novo_slot_antigo_brt")
        ]

        # Os vídeos novos NÃO devem ter agendado_para_brt preenchido antes do upload real
        for novo in novos:
            self.assertIsNone(novo.get("agendado_para_brt"))
            self.assertIsNone(novo.get("agendado_para_utc"))

        # Os vídeos postergados devem estar atualizados tanto no manifesto quanto em memória
        # e estritamente depois do horário original
        for r in remanejamentos:
            c_antigo = r["corte_antigo"]
            self.assertIn(c_antigo["id"], salvos_manifesto)
            self.assertEqual(
                c_antigo["agendado_para_brt"],
                r["novo_slot_antigo_brt"].strftime("%Y-%m-%d %H:%M"),
            )
            self.assertGreater(r["novo_slot_antigo_brt"], r["slot_alvo_brt"])

        plano = agendador.planejar_agenda(
            tarefas_manifesto=tarefas,
            tarefas_selecionadas=novos,
            por_dia=6,
            agora=agora,
            slots_reservados=slots_reservados,
            slots_ocupados_extra=slots_ocupados_extra,
        )
        mapa_plano = {t["id"]: dt for t, dt, _ in plano}

        # Os 2 cortes quentes DEVEM ocupar exatamente os 2 slots nobres libertados (06/12 20:00 e 07/12 08:30)
        self.assertEqual(mapa_plano["wK9j7D8b1GU_2"], datetime(2026, 12, 6, 20, 0))
        self.assertEqual(mapa_plano["tx3-2mbZGWg_2"], datetime(2026, 12, 7, 8, 30))

        # O 3º corte deve ir para 08/12 17:30 (pois 08/12 11:30 e 14:30 receberam os postergados!)
        self.assertEqual(mapa_plano["JgZIN_Nz2vM_3"], datetime(2026, 12, 8, 17, 30))

        # Verificação geral: zero colisões no calendário completo
        todos_horarios = [
            datetime.strptime(t["agendado_para_brt"], "%Y-%m-%d %H:%M")
            for t in tarefas
            if t.get("agendado_para_brt")
        ] + [dt for _, dt, _ in plano]
        self.assertEqual(len(todos_horarios), len(set(todos_horarios)))

    def test_simular_tambem_gera_plano_sem_colisoes_e_nao_altera_manifesto(self):
        agora = self._agora_base()
        tarefas, novos = self._criar_manifesto_cenario_colisao()

        with (
            patch.object(reagendador_youtube, "atualizar_horario_youtube") as mock_up,
            patch.object(reagendador_youtube.manifesto, "atualizar_campos") as mock_man,
        ):
            remanejamentos = reagendador_youtube.reorganizar_grade_youtube(
                tarefas_manifesto=tarefas,
                cortes_novos_renderizados=novos,
                simular=True,
                agora=agora,
                por_dia=6,
            )

        mock_up.assert_not_called()
        mock_man.assert_not_called()
        self.assertEqual(len(remanejamentos), 2)
        for r in remanejamentos:
            self.assertTrue(r.get("simulado"))
            self.assertFalse(r.get("executado"))

        slots_reservados = {
            r["corte_novo"]["id"]: r["slot_alvo_brt"]
            for r in remanejamentos
            if r.get("simulado")
        }
        slots_ocupados_extra = [
            r["novo_slot_antigo_brt"]
            for r in remanejamentos
            if r.get("simulado") and r.get("novo_slot_antigo_brt")
        ]
        # No simular, o manifesto não foi modificado, portanto os slots originais de c_antigo
        # permanecem no manifesto, mas ocupados_base em simular deve refletir a troca
        plano = agendador.planejar_agenda(
            tarefas_manifesto=tarefas,
            tarefas_selecionadas=novos,
            por_dia=6,
            agora=agora,
            slots_reservados=slots_reservados,
            slots_ocupados_extra=slots_ocupados_extra,
        )
        mapa_plano = {t["id"]: dt for t, dt, _ in plano}
        self.assertEqual(mapa_plano["wK9j7D8b1GU_2"], datetime(2026, 12, 6, 20, 0))
        self.assertEqual(mapa_plano["tx3-2mbZGWg_2"], datetime(2026, 12, 7, 8, 30))
        self.assertEqual(mapa_plano["JgZIN_Nz2vM_3"], datetime(2026, 12, 8, 17, 30))

    def test_falha_api_em_um_swap_nao_reserva_slot_nobre_e_evita_colisao(self):
        agora = self._agora_base()
        tarefas, novos = self._criar_manifesto_cenario_colisao()
        mock_yt = MagicMock()
        # Primeiro swap falha, segundo sucede
        with (
            patch.object(reagendador_youtube, "atualizar_horario_youtube", side_effect=[False, True]),
            patch.object(reagendador_youtube.manifesto, "atualizar_campos") as mock_man,
        ):
            remanejamentos = reagendador_youtube.reorganizar_grade_youtube(
                tarefas_manifesto=tarefas,
                cortes_novos_renderizados=novos,
                youtube=mock_yt,
                simular=False,
                agora=agora,
                por_dia=6,
            )

        self.assertEqual(len(remanejamentos), 2)
        self.assertFalse(remanejamentos[0]["executado"])
        self.assertTrue(remanejamentos[1]["executado"])
        mock_man.assert_called_once()

        slots_reservados = {
            r["corte_novo"]["id"]: r["slot_alvo_brt"]
            for r in remanejamentos
            if r.get("executado")
        }
        slots_ocupados_extra = [
            r["novo_slot_antigo_brt"]
            for r in remanejamentos
            if r.get("executado") and r.get("novo_slot_antigo_brt")
        ]
        plano = agendador.planejar_agenda(
            tarefas_manifesto=tarefas,
            tarefas_selecionadas=novos,
            por_dia=6,
            agora=agora,
            slots_reservados=slots_reservados,
            slots_ocupados_extra=slots_ocupados_extra,
        )
        horarios_plano = [dt for _, dt, _ in plano]
        # Não pode ocupar 06/12 20:00 porque o swap 0 falhou
        self.assertNotIn(datetime(2026, 12, 6, 20, 0), horarios_plano)
        # Swap 1 sucedeu -> tx3-2mbZGWg_2 deve ocupar 07/12 08:30
        mapa_plano = {t["id"]: dt for t, dt, _ in plano}
        self.assertEqual(mapa_plano["tx3-2mbZGWg_2"], datetime(2026, 12, 7, 8, 30))

    def test_publicar_youtube_seleciona_limite_antes_de_reorganizar_e_nao_reorganiza_imediato(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            out_dir = tmp / "cortes_prontos"
            out_dir.mkdir()
            criado_recente = datetime.now().isoformat(timespec="seconds")
            tarefas = []
            for i in range(1, 5):
                mp4 = out_dir / f"corte_t_{i}_v.mp4"
                mp4.write_bytes(b"0")
                tarefas.append(
                    {
                        "id": f"t_{i}",
                        "tipo": "short",
                        "status": "renderizado",
                        "arquivo_final": f"cortes_prontos/{mp4.name}",
                        "nota_afinidade": 95,
                        "packaging_score": 90,
                        "criado_em": criado_recente,
                        "title": f"LULA ao vivo {i}",
                        "video_path": f"v_{i}.mp4",
                    }
                )

            chamadas_reorg = []

            def fake_reorg(**kwargs):
                chamadas_reorg.append(list(kwargs["cortes_novos_renderizados"]))
                return []

            # 1. Por padrão (sem --permitir-reagendamento), não chama reorganizar_grade_youtube
            with (
                patch.object(publicar_youtube, "BASE_DIR", tmp),
                patch.object(publicar_youtube, "OUTPUT_DIR", out_dir),
                patch.object(publicar_youtube.manifesto, "carregar", return_value=tarefas),
                patch("reagendador_youtube.reorganizar_grade_youtube", side_effect=fake_reorg),
                patch.object(
                    sys,
                    "argv",
                    ["publicar_youtube.py", "--todos", "--por-dia", "6", "--limite", "2", "--simular"],
                ),
            ):
                with self.assertRaises(SystemExit) as cm:
                    publicar_youtube.main()
                self.assertEqual(cm.exception.code, 0)

            self.assertEqual(len(chamadas_reorg), 0)

            # 2. Com --permitir-reagendamento, seleciona o limite antes de reorganizar
            chamadas_reorg.clear()
            with (
                patch.object(publicar_youtube, "BASE_DIR", tmp),
                patch.object(publicar_youtube, "OUTPUT_DIR", out_dir),
                patch.object(publicar_youtube.manifesto, "carregar", return_value=tarefas),
                patch("reagendador_youtube.reorganizar_grade_youtube", side_effect=fake_reorg),
                patch.object(
                    sys,
                    "argv",
                    [
                        "publicar_youtube.py",
                        "--todos",
                        "--por-dia",
                        "6",
                        "--limite",
                        "2",
                        "--permitir-reagendamento",
                        "--simular",
                    ],
                ),
            ):
                with self.assertRaises(SystemExit) as cm:
                    publicar_youtube.main()
                self.assertEqual(cm.exception.code, 0)

            self.assertEqual(len(chamadas_reorg), 1)
            self.assertEqual(len(chamadas_reorg[0]), 2)

            # 3. Mesmo com --permitir-reagendamento, --imediato não chama reorganizar_grade_youtube
            chamadas_reorg.clear()
            with (
                patch.object(publicar_youtube, "BASE_DIR", tmp),
                patch.object(publicar_youtube, "OUTPUT_DIR", out_dir),
                patch.object(publicar_youtube.manifesto, "carregar", return_value=tarefas),
                patch("reagendador_youtube.reorganizar_grade_youtube", side_effect=fake_reorg),
                patch.object(
                    sys,
                    "argv",
                    [
                        "publicar_youtube.py",
                        "--todos",
                        "--imediato",
                        "--limite",
                        "2",
                        "--permitir-reagendamento",
                        "--simular",
                    ],
                ),
            ):
                with self.assertRaises(SystemExit) as cm:
                    publicar_youtube.main()
                self.assertEqual(cm.exception.code, 0)

            self.assertEqual(len(chamadas_reorg), 0)

    def test_resolver_colisoes_agenda_move_excedentes_para_proximos_slots_livres(self):
        agora = datetime(2026, 12, 5, 22, 30, 0)
        tarefas = [
            {
                "id": "g8KevGmnNsU_3",
                "tipo": "short",
                "status": "publicado",
                "youtube_video_id": "SDtOcWy0IVA",
                "agendado_para_brt": "2026-12-08 08:30",
                "agendado_para_utc": "2026-12-08T11:30:00Z",
                "nota_afinidade": 85,
                "criado_em": "2026-12-03T10:00:00",
                "title": "Comissão em Brasília",
            },
            {
                "id": "wK9j7D8b1GU_3",
                "tipo": "short",
                "status": "publicado",
                "youtube_video_id": "eB6IwAJKHgk",
                "agendado_para_brt": "2026-12-08 08:30",
                "agendado_para_utc": "2026-12-08T11:30:00Z",
                "nota_afinidade": 95,
                "criado_em": "2026-12-04T18:00:00",
                "title": "LULA dispara no Mercosul",
            },
            {
                "id": "longo_PP86IvXywUc_1",
                "tipo": "longo",
                "status": "publicado",
                "youtube_video_id": "_k5o7eiKmVw",
                "agendado_para_brt": "2026-12-08 11:30",
                "agendado_para_utc": "2026-12-08T14:30:00Z",
                "nota_afinidade": 80,
                "criado_em": "2026-12-02T10:00:00",
                "title": "Ponte Brasil-Bolívia",
            },
            {
                "id": "wK9j7D8b1GU_2",
                "tipo": "short",
                "status": "publicado",
                "youtube_video_id": "bcIAlKQBMVc",
                "agendado_para_brt": "2026-12-08 11:30",
                "agendado_para_utc": "2026-12-08T14:30:00Z",
                "nota_afinidade": 95,
                "criado_em": "2026-12-04T18:00:00",
                "title": "LULA critica acordos separados",
            },
            {
                "id": "tx3-2mbZGWg_2",
                "tipo": "short",
                "status": "publicado",
                "youtube_video_id": "4MdSuZwOM4M",
                "agendado_para_brt": "2026-12-08 17:30",
                "agendado_para_utc": "2026-12-08T20:30:00Z",
                "nota_afinidade": 90,
                "criado_em": "2026-12-04T18:00:00",
                "title": "Câmara aprova Big Techs",
            },
        ]
        # Preenche 06/12 e 07/12 para garantir que 08/12 20:00 e 22:30 sejam os próximos livres
        for dt_brt, idx in [
            ("2026-12-06 08:30", "1"), ("2026-12-06 11:30", "2"), ("2026-12-06 14:30", "3"),
            ("2026-12-06 17:30", "4"), ("2026-12-06 20:00", "5"), ("2026-12-06 22:30", "6"),
            ("2026-12-07 08:30", "7"), ("2026-12-07 11:30", "8"), ("2026-12-07 14:30", "9"),
            ("2026-12-07 17:30", "10"), ("2026-12-07 20:00", "11"), ("2026-12-07 22:30", "12"),
            ("2026-12-08 14:30", "13"),
        ]:
            tarefas.append(
                {
                    "id": f"fill_{idx}",
                    "tipo": "short",
                    "status": "publicado",
                    "youtube_video_id": f"yt_{idx}",
                    "agendado_para_brt": dt_brt,
                    "agendado_para_utc": agendador.brt_para_utc_iso(
                        datetime.strptime(dt_brt, "%Y-%m-%d %H:%M")
                    ),
                }
            )

        updates_api = []
        salvos = {}
        with (
            patch.object(
                reagendador_youtube,
                "atualizar_horario_youtube",
                side_effect=lambda yt, vid, iso: updates_api.append((vid, iso)) or True,
            ),
            patch.object(
                reagendador_youtube.manifesto,
                "atualizar_campos",
                side_effect=lambda u: salvos.update(u) or len(u),
            ),
        ):
            movidos = reagendador_youtube.resolver_colisoes_agenda(
                tarefas_manifesto=tarefas,
                youtube=MagicMock(),
                por_dia=6,
                simular=False,
                agora=agora,
            )

        self.assertEqual(len(movidos), 2)
        # Mantém os de maior score nos slots originais e move os de menor score para 08/12 20:00 e 22:30
        movidos_ids = {m["tarefa"]["id"]: m["novo_slot_brt"] for m in movidos}
        self.assertEqual(movidos_ids["g8KevGmnNsU_3"], datetime(2026, 12, 8, 20, 0))
        self.assertEqual(movidos_ids["longo_PP86IvXywUc_1"], datetime(2026, 12, 8, 22, 30))
        self.assertEqual(len(updates_api), 2)
        self.assertEqual(len(salvos), 2)

        # Sem colisões restantes após resolver_colisoes_agenda
        horarios = [t["agendado_para_brt"] for t in tarefas if t.get("agendado_para_brt")]
        self.assertEqual(len(horarios), len(set(horarios)))


if __name__ == "__main__":
    unittest.main()
