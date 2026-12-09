import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import avaliar_metricas_kwai
import pipeline_kwai


class _FakeUiElem:
    def __init__(self, device, **criteria):
        self.device = device
        self.criteria = criteria

    def _matches(self):
        return self.device._find_elements(**self.criteria)

    @property
    def exists(self):
        return len(self._matches()) > 0

    @property
    def info(self):
        if hasattr(self, "_single"):
            return self._single
        m = self._matches()
        return m[0] if m else {}

    def click(self):
        m = self._matches()
        if not m:
            raise RuntimeError(f"Elemento não encontrado: {self.criteria}")
        elem = m[0]
        self.device.ui_clicks.append((self.criteria, elem))
        if self.device.on_ui_click:
            self.device.on_ui_click(self.criteria, elem)

    def __iter__(self):
        for item in self._matches():
            obj = _FakeUiElem(self.device, **self.criteria)
            obj._single = item
            yield obj


class _FakeDevice:
    def __init__(self, width=720, height=1280):
        self.width = width
        self.height = height
        self.screen_states = [True]
        self.shell_cmds = []
        self.app_stops = []
        self.app_starts = []
        self.presses = []
        self.clicks = []
        self.ui_clicks = []
        self.screen_on_calls = 0
        self.current_app = {"package": "com.kwai.video", "activity": "com.yxcorp.gifshow.HomeActivity"}
        self.elements = []  # lista de dicts {resourceId, text, description, bounds}
        self.xml_queue = []
        self.on_ui_click = None
        self.on_app_start = None

    @property
    def info(self):
        val = self.screen_states.pop(0) if len(self.screen_states) > 1 else self.screen_states[0]
        return {"screenOn": val, "displayWidth": self.width, "displayHeight": self.height}

    def screen_on(self):
        self.screen_on_calls += 1

    def shell(self, cmd):
        self.shell_cmds.append(cmd)
        return ""

    def app_stop(self, pkg):
        self.app_stops.append(pkg)

    def app_start(self, pkg):
        self.app_starts.append(pkg)
        if self.on_app_start:
            self.on_app_start(pkg)

    def app_current(self):
        return dict(self.current_app)

    def press(self, key):
        self.presses.append(key)

    def window_size(self):
        return self.width, self.height

    def click(self, x, y):
        self.clicks.append((x, y))

    def dump_hierarchy(self):
        if len(self.xml_queue) > 1:
            return self.xml_queue.pop(0)
        if self.xml_queue:
            return self.xml_queue[0]
        return "<hierarchy/>"

    def _find_elements(self, **criteria):
        res = []
        for el in self.elements:
            ok = True
            if "resourceId" in criteria and el.get("resourceId") != criteria["resourceId"]:
                ok = False
            if "text" in criteria and el.get("text") != criteria["text"]:
                ok = False
            if "textContains" in criteria and criteria["textContains"] not in (el.get("text") or ""):
                ok = False
            if "description" in criteria and el.get("description") != criteria["description"]:
                ok = False
            if "descriptionContains" in criteria and criteria["descriptionContains"] not in (el.get("description") or ""):
                ok = False
            if ok:
                res.append(el)
        return res

    def __call__(self, **criteria):
        return _FakeUiElem(self, **criteria)


class TestAvaliarMetricasKwai(unittest.TestCase):
    def test_acordar_tela_adb_executa_wakeup_e_dismiss_keyguard(self):
        dev = _FakeDevice()
        dev.screen_states = [False, True]

        with patch.object(avaliar_metricas_kwai.time, "sleep"):
            avaliar_metricas_kwai.acordar_tela_adb(dev)

        self.assertGreaterEqual(dev.screen_on_calls, 2)
        self.assertIn("input keyevent KEYCODE_WAKEUP", dev.shell_cmds)
        self.assertIn("wm dismiss-keyguard", dev.shell_cmds)

    def test_abrir_perfil_kwai_forca_retorno_home_e_clica_perfil_por_seletor_ui(self):
        dev = _FakeDevice()
        # Mesmo se já estivesse vendo um thumb antigo, deve forçar restart limpo ao início do app!
        dev.elements = [
            {"resourceId": "com.kwai.video.basis_extension:id/thumb", "bounds": {"left": 0, "top": 300, "right": 240, "bottom": 600}},
        ]

        xml_home = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/user_name" text="@TerceiroHome" bounds="[20,900][300,950]" />
          <node resource-id="com.kwai.video.basis:id/like_count_view" text="180,6 mil" bounds="[600,700][700,750]" />
        </hierarchy>
        """
        xml_perfil = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/user_name" text="Mathilda News" bounds="[40,120][420,180]" />
          <node resource-id="com.kwai.video.basis:id/kwai_id" text="Kwai ID: rdsdogsLover" bounds="[40,185][420,225]" />
          <node resource-id="com.kwai.video.basis_extension:id/thumb" bounds="[10,420][230,740]" />
        </hierarchy>
        """

        def ao_iniciar(pkg):
            # Na tela inicial após reiniciar, há um modal 'Pular', feed Home e a aba 'Perfil' na barra inferior
            dev.current_app = {"package": "com.kwai.video", "activity": "HomeActivity"}
            dev.xml_queue = [xml_home]
            dev.elements = [
                {"resourceId": "com.kwai.video.basis:id/skip", "text": "Pular", "bounds": {"left": 600, "top": 50, "right": 700, "bottom": 100}},
                {"resourceId": "com.kwai.video.basis:id/consume_tab_text", "text": "Perfil", "bounds": {"left": 580, "top": 1180, "right": 690, "bottom": 1260}},
            ]

        def ao_clicar_ui(criteria, elem):
            if elem.get("text") == "Perfil":
                dev.xml_queue = [xml_perfil]
                dev.elements.append(
                    {"resourceId": "com.kwai.video.basis_extension:id/thumb", "bounds": {"left": 10, "top": 420, "right": 230, "bottom": 740}}
                )

        dev.on_app_start = ao_iniciar
        dev.on_ui_click = ao_clicar_ui

        with (
            patch.dict(os.environ, {"KWAI_PERFIL_IDENTIFICADORES": ""}),
            patch.object(avaliar_metricas_kwai.time, "sleep"),
        ):
            ok = avaliar_metricas_kwai.abrir_perfil_kwai(dev)

        self.assertTrue(ok)
        self.assertIn(avaliar_metricas_kwai.KWAI_PACKAGE, dev.app_stops)
        self.assertIn(avaliar_metricas_kwai.KWAI_PACKAGE, dev.app_starts)
        self.assertEqual(dev.clicks, [])  # Nenhum clique por coordenada fixa na navegação!
        self.assertTrue(any(el.get("text") == "Perfil" for _, el in dev.ui_clicks))

    def test_clicar_aba_perfil_ignora_texto_perfil_fora_da_barra_inferior(self):
        dev = _FakeDevice(width=720, height=1280)
        # Simula um falso positivo 'Perfil' no topo (top=120) e o real na barra inferior (top=1180)
        dev.elements = [
            {"resourceId": "outro:id/titulo", "text": "Perfil", "bounds": {"left": 200, "top": 120, "right": 400, "bottom": 180}},
            {"resourceId": "outro:id/tab_me", "text": "Perfil", "bounds": {"left": 580, "top": 1180, "right": 700, "bottom": 1260}},
        ]

        with patch.object(avaliar_metricas_kwai.time, "sleep"):
            ok = avaliar_metricas_kwai._clicar_aba_perfil(dev, timeout=1.0)

        self.assertTrue(ok)
        self.assertEqual(dev.clicks, [(640, 1220)])

    def test_localizar_primeiro_video_nao_fixado_inspeciona_xml_antes_de_rolar_e_evita_barra_inferior(self):
        dev = _FakeDevice(width=720, height=1280)
        # Primeiro XML já tem perfil confirmado + 1 vídeo fixado e 1 vídeo não fixado na faixa segura
        xml = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/user_name" text="Mathilda News" bounds="[40,120][420,180]" />
          <node resource-id="com.kwai.video.basis:id/kwai_id" text="Kwai ID: rdsdogsLover" bounds="[40,185][420,225]" />
          <node resource-id="com.kwai.video.basis:id/id_home_bottom_tab_me" bounds="[576,1180][720,1280]" />
          <node resource-id="com.kwai.video.basis_extension:id/thumb" bounds="[10,360][230,680]" />
          <node resource-id="com.kwai.video.basis_extension:id/top_label" text="Fixado" bounds="[20,370][120,400]" />
          <node resource-id="com.kwai.video.basis_extension:id/thumb" bounds="[245,360][465,680]" />
        </hierarchy>
        """
        dev.xml_queue = [xml]

        with (
            patch.dict(os.environ, {"KWAI_PERFIL_IDENTIFICADORES": ""}),
            patch.object(avaliar_metricas_kwai, "abrir_perfil_kwai", return_value=True),
            patch.object(avaliar_metricas_kwai.time, "sleep"),
        ):
            coord = avaliar_metricas_kwai.localizar_primeiro_video_nao_fixado(dev)

        self.assertEqual(coord, (355, 520))
        # Não precisou dar swipe cego porque já havia thumb válido na tela!
        self.assertFalse(any("input swipe" in c for c in dev.shell_cmds))

    def test_main_respeita_espera_inicial_e_pipeline_passa_argumento(self):
        sleeps = []
        with (
            patch.object(avaliar_metricas_kwai.manifesto, "carregar", return_value=[{"id": "c1", "publicado_kwai": True, "kwai_publicado_em": "2026-12-05T18:00:00"}]),
            patch.object(avaliar_metricas_kwai.publicar_kwai, "conectar_dispositivo", return_value=(_FakeDevice(), "127.0.0.1:6610")),
            patch.object(avaliar_metricas_kwai, "coletar_metricas_kwai", return_value=[]),
            patch.object(avaliar_metricas_kwai.time, "sleep", side_effect=lambda s: sleeps.append(s)),
            patch.object(sys, "argv", ["avaliar_metricas_kwai.py", "--espera-inicial", "22", "--limite", "5"]),
        ):
            with self.assertRaises(SystemExit):
                avaliar_metricas_kwai.main()
        self.assertIn(22, sleeps)

        # Verifica que pipeline_kwai passa --espera-inicial para avaliar_metricas_kwai.py
        comandos = []
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(pipeline_kwai, "LOGS_DIR", Path(tmp) / "logs"),
            patch.object(pipeline_kwai, "LOCK_FILE", Path(tmp) / ".kwai.lock"),
            patch.object(pipeline_kwai, "YOUTUBE_LOCK_FILE", Path(tmp) / ".yt.lock"),
            patch.object(pipeline_kwai, "_executar_etapa", side_effect=lambda n, c, l: comandos.append((n, c)) or True),
            patch.object(sys, "argv", ["pipeline_kwai.py", "--espera-metricas", "25"]),
        ):
            pipeline_kwai.main()
        cmds_metricas = [c for n, c in comandos if "avaliar_metricas_kwai.py" in c]
        self.assertEqual(len(cmds_metricas), 1)
        self.assertIn("--espera-inicial", cmds_metricas[0])
        self.assertIn("25", cmds_metricas[0])

    def test_xml_confirma_perfil_alvo_valida_handle_e_rejeita_feed_home_e_outro_perfil(self):
        alvos = ("rdsdogsLover", "Mathilda News")

        xml_handle = '<hierarchy><node text="@rdsdogsLover" bounds="[40,180][350,220]" /></hierarchy>'
        xml_kwai_id = '<hierarchy><node text="Kwai ID: rdsdogsLover" bounds="[40,180][350,220]" /></hierarchy>'
        xml_nome = '<hierarchy><node text="mathilda news" bounds="[40,120][400,170]" /></hierarchy>'
        xml_desc = '<hierarchy><node content-desc="Perfil Mathilda News" bounds="[40,120][400,170]" /></hierarchy>'
        xml_like_oculto = """
        <hierarchy>
          <node text="@rdsdogsLover" bounds="[40,180][350,220]" />
          <node resource-id="com.kwai.video.basis:id/like_count_view" text="180,6 mil" visible-to-user="false" bounds="[600,700][700,750]" />
          <node resource-id="com.kwai.video.basis:id/comment_count_view" text="713" bounds="[0,0][0,0]" />
        </hierarchy>
        """
        for ok_xml in (xml_handle, xml_kwai_id, xml_nome, xml_desc, xml_like_oculto):
            self.assertTrue(avaliar_metricas_kwai.xml_confirma_perfil_alvo(ok_xml, identificadores=alvos))

        xml_outro = '<hierarchy><node resource-id="com.kwai.video.basis:id/user_name" text="OutroCanal" bounds="[40,120][400,170]" /></hierarchy>'
        xml_substring = '<hierarchy><node text="rdsdogsLoverFake" bounds="[40,120][400,170]" /></hierarchy>'
        xml_feed_com_nome = """
        <hierarchy>
          <node text="Mathilda News" bounds="[40,900][350,950]" />
          <node resource-id="com.kwai.video.basis:id/like_count_view" text="8468" bounds="[600,700][700,750]" />
        </hierarchy>
        """
        xml_browse_visivel = """
        <hierarchy>
          <node text="@rdsdogsLover" bounds="[40,180][350,220]" />
          <node resource-id="com.kwai.video.basis:id/bottom_browse_record_text" text="180,6 mil Visualizações" bounds="[20,1150][400,1200]" />
        </hierarchy>
        """
        for bad_xml in ("", "<invalido", xml_outro, xml_substring, xml_feed_com_nome, xml_browse_visivel):
            self.assertFalse(avaliar_metricas_kwai.xml_confirma_perfil_alvo(bad_xml, identificadores=alvos))
        self.assertFalse(avaliar_metricas_kwai.xml_confirma_perfil_alvo(xml_handle, identificadores=[]))

    def test_abrir_perfil_kwai_rejeita_feed_home_com_user_name_alheio_e_tenta_novamente(self):
        dev = _FakeDevice()
        tentativa_atual = {"n": 0}

        xml_feed_alheio = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/user_name" text="CanalAleatorio" bounds="[20,900][300,950]" />
          <node resource-id="com.kwai.video.basis:id/like_count_view" text="8468" bounds="[600,700][700,750]" />
        </hierarchy>
        """
        xml_perfil_real = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/user_name" text="Mathilda News" bounds="[40,120][420,180]" />
          <node resource-id="com.kwai.video.basis:id/kwai_id" text="Kwai ID: rdsdogsLover" bounds="[40,185][420,225]" />
          <node resource-id="com.kwai.video.basis_extension:id/thumb" bounds="[10,420][230,740]" />
        </hierarchy>
        """

        def ao_iniciar(pkg):
            tentativa_atual["n"] += 1
            dev.current_app = {"package": "com.kwai.video", "activity": "HomeActivity"}
            dev.xml_queue = [xml_feed_alheio]
            dev.elements = [
                {"resourceId": "com.kwai.video.basis:id/consume_tab_text", "text": "Perfil", "bounds": {"left": 580, "top": 1180, "right": 690, "bottom": 1260}},
            ]

        def ao_clicar_ui(criteria, elem):
            if elem.get("text") == "Perfil":
                if tentativa_atual["n"] == 1:
                    # Tentativa 1 continua presa no feed Home com user_name alheio
                    dev.xml_queue = [xml_feed_alheio]
                else:
                    # Tentativa 2 abre o perfil real
                    dev.xml_queue = [xml_perfil_real]

        dev.on_app_start = ao_iniciar
        dev.on_ui_click = ao_clicar_ui

        agora_fake = [1000.0]

        def fake_sleep(seg):
            agora_fake[0] += float(seg)

        with (
            patch.dict(os.environ, {"KWAI_PERFIL_IDENTIFICADORES": ""}),
            patch.object(avaliar_metricas_kwai.time, "sleep", side_effect=fake_sleep),
            patch.object(avaliar_metricas_kwai.time, "time", side_effect=lambda: agora_fake[0]),
        ):
            ok = avaliar_metricas_kwai.abrir_perfil_kwai(dev, max_tentativas=2)

        self.assertTrue(ok)
        self.assertEqual(len(dev.app_starts), 2)

    def test_localizar_primeiro_video_nao_fixado_aborta_se_hierarquia_nao_confirma_perfil_alvo(self):
        dev = _FakeDevice(width=720, height=1280)
        # Tela tem um thumb exatamente em (255, 540), mas pertence a outro perfil/tela
        xml_outro_perfil = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/user_name" text="OutroPerfil" bounds="[40,120][420,180]" />
          <node resource-id="com.kwai.video.basis_extension:id/thumb" bounds="[135,380][375,700]" />
        </hierarchy>
        """
        dev.xml_queue = [xml_outro_perfil]

        with (
            patch.dict(os.environ, {"KWAI_PERFIL_IDENTIFICADORES": ""}),
            patch.object(avaliar_metricas_kwai, "abrir_perfil_kwai", return_value=True),
            patch.object(avaliar_metricas_kwai.time, "sleep"),
        ):
            coord = avaliar_metricas_kwai.localizar_primeiro_video_nao_fixado(dev)

        self.assertIsNone(coord)
        self.assertFalse(any("input swipe" in c for c in dev.shell_cmds))

    def test_validar_sanidade_metricas_kwai_bloqueia_3_consecutivos_identicos_e_aceita_2(self):
        agora = datetime(2026, 12, 6, 19, 15, 0)
        base_antiga = "2026-12-01T12:00:00"

        # 2 consecutivos iguais seguidos de diferente (caso real de 04/12): permitido
        dois_iguais = [
            {"id": "a", "views": 406, "likes": 13, "comments": 1, "kwai_publicado_em": base_antiga},
            {"id": "b", "views": 406, "likes": 13, "comments": 1, "kwai_publicado_em": base_antiga},
            {"id": "c", "views": 566, "likes": 23, "comments": 0, "kwai_publicado_em": base_antiga},
        ]
        self.assertEqual(avaliar_metricas_kwai.validar_sanidade_metricas_kwai(dois_iguais, agora=agora), (True, None))

        # 3 ocorrências iguais NÃO consecutivas: permitido
        nao_consecutivos = [
            {"id": "a", "views": 500, "likes": 12, "comments": 1, "kwai_publicado_em": base_antiga},
            {"id": "b", "views": 500, "likes": 12, "comments": 1, "kwai_publicado_em": base_antiga},
            {"id": "c", "views": 600, "likes": 15, "comments": 0, "kwai_publicado_em": base_antiga},
            {"id": "d", "views": 500, "likes": 12, "comments": 1, "kwai_publicado_em": base_antiga},
        ]
        self.assertEqual(avaliar_metricas_kwai.validar_sanidade_metricas_kwai(nao_consecutivos, agora=agora), (True, None))

        # 3 consecutivos idênticos (incidente 180620/8468/713 e também 0/0/0): bloqueado
        for tupla in ((180620, 8468, 713), (0, 0, 0)):
            with self.subTest(tupla=tupla):
                v, l, c = tupla
                tres_iguais = [
                    {"id": "x1", "views": v, "likes": l, "comments": c, "kwai_publicado_em": base_antiga},
                    {"id": "x2", "views": v, "likes": l, "comments": c, "kwai_publicado_em": base_antiga},
                    {"id": "x3", "views": v, "likes": l, "comments": c, "kwai_publicado_em": base_antiga},
                ]
                ok, motivo = avaliar_metricas_kwai.validar_sanidade_metricas_kwai(tres_iguais, agora=agora)
                self.assertFalse(ok)
                self.assertIsNotNone(motivo)
                assert motivo is not None
                self.assertIn("consecutivo", motivo.lower())

    def test_validar_sanidade_metricas_kwai_bloqueia_video_recem_publicado_com_muitas_views(self):
        agora = datetime(2026, 12, 6, 19, 11, 6)
        pub_51s = (agora - timedelta(seconds=51)).isoformat(timespec="seconds")
        pub_10m = (agora - timedelta(minutes=10)).isoformat(timespec="seconds")

        for views_anomalo in (180620, 10000):
            with self.subTest(views=views_anomalo):
                ok, motivo = avaliar_metricas_kwai.validar_sanidade_metricas_kwai(
                    [{"id": "rec1", "views": views_anomalo, "likes": 8468, "comments": 713, "kwai_publicado_em": pub_51s}],
                    agora=agora,
                )
                self.assertFalse(ok)
                self.assertIsNotNone(motivo)

        self.assertEqual(
            avaliar_metricas_kwai.validar_sanidade_metricas_kwai(
                [{"id": "rec_ok_0", "views": 0, "likes": 0, "comments": 0, "kwai_publicado_em": pub_51s}],
                agora=agora,
            ),
            (True, None),
        )
        self.assertEqual(
            avaliar_metricas_kwai.validar_sanidade_metricas_kwai(
                [{"id": "rec_ok_250", "views": 250, "likes": 5, "comments": 0, "kwai_publicado_em": pub_51s}],
                agora=agora,
            ),
            (True, None),
        )
        self.assertEqual(
            avaliar_metricas_kwai.validar_sanidade_metricas_kwai(
                [{"id": "antigo_50k", "views": 50000, "likes": 1200, "comments": 40, "kwai_publicado_em": pub_10m}],
                agora=agora,
            ),
            (True, None),
        )

    def test_coletar_metricas_kwai_aborta_cedo_em_repeticao_ou_anomalia_e_volta_com_back(self):
        xml_player_viral_falso = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/bottom_browse_record_text" text="180,62 mil Visualizações" />
          <node resource-id="com.kwai.video.basis:id/like_count_view" text="8468" />
          <node resource-id="com.kwai.video.basis:id/comment_count_view" text="713" />
        </hierarchy>
        """

        # Cenário A: 5 tarefas antigas, player trava sempre na mesma tela (3 repetições -> aborta com 2 swipes)
        dev_a = _FakeDevice()
        dev_a.elements = [{"resourceId": "com.kwai.video.basis:id/like_count_view"}]
        dev_a.xml_queue = [xml_player_viral_falso]
        tarefas_antigas = [
            {"id": f"old_{i}", "title": f"Vídeo {i}", "start": 0, "end": 60, "kwai_publicado_em": "2026-12-01T10:00:00"}
            for i in range(5)
        ]
        with (
            patch.object(avaliar_metricas_kwai, "localizar_primeiro_video_nao_fixado", return_value=(355, 520)),
            patch.object(avaliar_metricas_kwai.time, "sleep"),
        ):
            res_a = avaliar_metricas_kwai.coletar_metricas_kwai(dev_a, tarefas_antigas)

        self.assertEqual(res_a, [])
        swipes_a = [c for c in dev_a.shell_cmds if "input swipe" in c]
        self.assertEqual(len(swipes_a), 2)
        self.assertIn("back", dev_a.presses)

        # Cenário B: vídeo publicado há 1 min com 180620 views -> aborta já no 1º vídeo (0 swipes)
        dev_b = _FakeDevice()
        dev_b.elements = [{"resourceId": "com.kwai.video.basis:id/like_count_view"}]
        dev_b.xml_queue = [xml_player_viral_falso]
        pub_1m = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
        tarefas_recentes = [
            {"id": "new_0", "title": "Recente", "start": 0, "end": 60, "kwai_publicado_em": pub_1m},
            {"id": "new_1", "title": "Outro", "start": 0, "end": 60, "kwai_publicado_em": "2026-12-01T10:00:00"},
        ]
        with (
            patch.object(avaliar_metricas_kwai, "localizar_primeiro_video_nao_fixado", return_value=(355, 520)),
            patch.object(avaliar_metricas_kwai.time, "sleep"),
        ):
            res_b = avaliar_metricas_kwai.coletar_metricas_kwai(dev_b, tarefas_recentes)

        self.assertEqual(res_b, [])
        swipes_b = [c for c in dev_b.shell_cmds if "input swipe" in c]
        self.assertEqual(len(swipes_b), 0)
        self.assertIn("back", dev_b.presses)

    def test_main_aborta_gravacao_sem_corromper_padroes_nem_manifesto_quando_sanidade_falha(self):
        cenarios = [
            (
                "tres_consecutivos_identicos",
                [
                    {
                        "id": f"c{i}",
                        "title": f"Corte {i}",
                        "titulo_capa": "CAPA",
                        "duracao": 60.0,
                        "kwai_publicado_em": "2026-12-01T10:00:00",
                        "views": 180620,
                        "likes": 8468,
                        "comments": 713,
                        "shares": 0,
                        "engajamento_pct": 5.08,
                        "atualizado_em": "2026-12-06T21:10:00",
                    }
                    for i in range(3)
                ],
            ),
            (
                "recem_publicado_com_muitas_views",
                [
                    {
                        "id": "c0",
                        "title": "Corte 0",
                        "titulo_capa": "CAPA",
                        "duracao": 60.0,
                        "kwai_publicado_em": (datetime.now() - timedelta(seconds=51)).isoformat(timespec="seconds"),
                        "views": 180620,
                        "likes": 8468,
                        "comments": 713,
                        "shares": 0,
                        "engajamento_pct": 5.08,
                        "atualizado_em": datetime.now().isoformat(timespec="seconds"),
                    }
                ],
            ),
        ]

        for nome, retorno_coleta in cenarios:
            with self.subTest(cenario=nome):
                with tempfile.TemporaryDirectory() as tmpdir:
                    tmp = Path(tmpdir)
                    padroes_json = tmp / "padroes_vencedores_kwai.json"
                    relatorio_md = tmp / "relatorio_desempenho_kwai.md"
                    conteudo_json_orig = '{"total_auditados": 20, "media_views": 582.4}'
                    conteudo_md_orig = "# Relatorio intacto\n"
                    padroes_json.write_text(conteudo_json_orig, encoding="utf-8")
                    relatorio_md.write_text(conteudo_md_orig, encoding="utf-8")

                    with (
                        patch.object(avaliar_metricas_kwai, "PROMPTS_DIR", tmp),
                        patch.object(avaliar_metricas_kwai, "CORTES_PRONTOS_DIR", tmp),
                        patch.object(avaliar_metricas_kwai, "PADROES_KWAI_JSON", padroes_json),
                        patch.object(avaliar_metricas_kwai, "RELATORIO_KWAI_MD", relatorio_md),
                        patch.object(avaliar_metricas_kwai.manifesto, "carregar", return_value=[{"id": "c0", "publicado_kwai": True, "kwai_publicado_em": "2026-12-01T10:00:00"}]),
                        patch.object(avaliar_metricas_kwai.manifesto, "salvar") as salvar_mock,
                        patch.object(avaliar_metricas_kwai.publicar_kwai, "conectar_dispositivo", return_value=(_FakeDevice(), "127.0.0.1:6610")),
                        patch.object(avaliar_metricas_kwai, "coletar_metricas_kwai", return_value=retorno_coleta),
                        patch.object(avaliar_metricas_kwai.time, "sleep"),
                        patch.object(sys, "argv", ["avaliar_metricas_kwai.py", "--espera-inicial", "0"]),
                    ):
                        with self.assertRaises(SystemExit) as ctx:
                            avaliar_metricas_kwai.main()
                        self.assertEqual(ctx.exception.code, 1)

                    salvar_mock.assert_not_called()
                    self.assertEqual(padroes_json.read_text(encoding="utf-8"), conteudo_json_orig)
                    self.assertEqual(relatorio_md.read_text(encoding="utf-8"), conteudo_md_orig)

    def test_xml_malformado_e_nos_invisiveis_nao_quebram_extracao_nem_grade(self):
        self.assertIsNone(avaliar_metricas_kwai._buscar_coord_primeiro_video_no_xml("<invalido", 1280))
        self.assertIsNone(avaliar_metricas_kwai._buscar_coord_primeiro_video_no_xml("", 1280))
        self.assertEqual(
            avaliar_metricas_kwai.extrair_metricas_tela_player("<invalido"),
            {"views": 0, "likes": 0, "comments": 0, "shares": 0, "legenda": ""},
        )

        xml_grade_com_invisivel = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis_extension:id/thumb" visible-to-user="false" bounds="[10,360][230,680]" />
          <node resource-id="com.kwai.video.basis_extension:id/thumb" bounds="[245,360][465,680]" />
        </hierarchy>
        """
        self.assertEqual(
            avaliar_metricas_kwai._buscar_coord_primeiro_video_no_xml(xml_grade_com_invisivel, 1280),
            (355, 520),
        )

        xml_player_com_invisivel = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/like_count_view" text="999999" visible-to-user="false" bounds="[600,700][700,750]" />
          <node resource-id="com.kwai.video.basis:id/like_count_view" text="42" bounds="[600,700][700,750]" />
          <node resource-id="com.kwai.video.basis:id/bottom_browse_record_text" text="500 Visualizações" bounds="[20,1150][300,1200]" />
        </hierarchy>
        """
        m = avaliar_metricas_kwai.extrair_metricas_tela_player(xml_player_com_invisivel)
        self.assertEqual(m["likes"], 42)
        self.assertEqual(m["views"], 500)

    def test_obter_identificadores_perfil_respeita_override_e_env(self):
        with patch.dict(os.environ, {"KWAI_PERFIL_IDENTIFICADORES": ""}):
            self.assertEqual(
                avaliar_metricas_kwai.obter_identificadores_perfil(),
                avaliar_metricas_kwai.KWAI_PERFIL_IDENTIFICADORES_PADRAO,
            )
        with patch.dict(os.environ, {"KWAI_PERFIL_IDENTIFICADORES": " @OutroCanal , Nome Display , outrocanal "}):
            self.assertEqual(
                avaliar_metricas_kwai.obter_identificadores_perfil(),
                ("OutroCanal", "Nome Display"),
            )
            self.assertEqual(
                avaliar_metricas_kwai.obter_identificadores_perfil("@Custom"),
                ("Custom",),
            )

    def test_validar_sanidade_metricas_kwai_borda_fuso_clock_skew_e_lista_vazia(self):
        ok_vazio, _ = avaliar_metricas_kwai.validar_sanidade_metricas_kwai([])
        self.assertFalse(ok_vazio)

        # Vídeo publicado há 30s com timestamp UTC (+00:00) comparado contra agora naive local
        agora_aware_local = datetime.now().astimezone().replace(microsecond=0)
        agora_naive_local = agora_aware_local.replace(tzinfo=None)
        pub_30s_utc = (agora_aware_local - timedelta(seconds=30)).astimezone(timezone.utc).isoformat()
        ok_utc, motivo_utc = avaliar_metricas_kwai.validar_sanidade_metricas_kwai(
            [{"id": "utc1", "views": 180620, "likes": 8468, "comments": 713, "kwai_publicado_em": pub_30s_utc}],
            agora=agora_naive_local,
        )
        self.assertFalse(ok_utc)
        self.assertIsNotNone(motivo_utc)

        # Clock skew negativo (-30s) com muitas views também deve ser bloqueado
        pub_skew = (agora_naive_local + timedelta(seconds=30)).isoformat(timespec="seconds")
        ok_skew, _ = avaliar_metricas_kwai.validar_sanidade_metricas_kwai(
            [{"id": "skew1", "views": 15000, "likes": 500, "comments": 20, "kwai_publicado_em": pub_skew}],
            agora=agora_naive_local,
        )
        self.assertFalse(ok_skew)

    def test_localizar_primeiro_video_nao_fixado_faz_retry_quando_grade_vazia_no_ciclo_1(self):
        dev = _FakeDevice(width=720, height=1280)
        xml_sem_thumbs = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/user_name" text="Mathilda News" bounds="[40,120][420,180]" />
        </hierarchy>
        """
        xml_com_thumb = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/user_name" text="Mathilda News" bounds="[40,120][420,180]" />
          <node resource-id="com.kwai.video.basis_extension:id/thumb" bounds="[245,360][465,680]" />
        </hierarchy>
        """
        # Ciclo 1: 4 leituras de espera + 5 de rolagem sem thumb; Ciclo 2: encontra thumb
        dev.xml_queue = [xml_sem_thumbs] * 9 + [xml_com_thumb]

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch.dict(os.environ, {"KWAI_PERFIL_IDENTIFICADORES": ""}),
            patch.object(avaliar_metricas_kwai, "LOGS_DIR", Path(tmpdir)),
            patch.object(avaliar_metricas_kwai, "abrir_perfil_kwai", return_value=True) as mock_abrir,
            patch.object(avaliar_metricas_kwai.time, "sleep"),
        ):
            coord = avaliar_metricas_kwai.localizar_primeiro_video_nao_fixado(dev, max_ciclos=2)

        self.assertEqual(coord, (355, 520))
        self.assertEqual(mock_abrir.call_count, 2)


if __name__ == "__main__":
    unittest.main()
