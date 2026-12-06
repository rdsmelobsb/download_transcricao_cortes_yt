import sys
import tempfile
import unittest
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

        def ao_iniciar(pkg):
            # Na tela inicial após reiniciar, há um modal 'Pular' e a aba 'Perfil' na barra inferior
            dev.current_app = {"package": "com.kwai.video", "activity": "HomeActivity"}
            dev.elements = [
                {"resourceId": "com.kwai.video.basis:id/skip", "text": "Pular", "bounds": {"left": 600, "top": 50, "right": 700, "bottom": 100}},
                {"resourceId": "com.kwai.video.basis:id/consume_tab_text", "text": "Perfil", "bounds": {"left": 580, "top": 1180, "right": 690, "bottom": 1260}},
            ]

        def ao_clicar_ui(criteria, elem):
            if elem.get("text") == "Perfil":
                dev.elements.append(
                    {"resourceId": "com.kwai.video.basis_extension:id/thumb", "bounds": {"left": 10, "top": 420, "right": 230, "bottom": 740}}
                )

        dev.on_app_start = ao_iniciar
        dev.on_ui_click = ao_clicar_ui

        with patch.object(avaliar_metricas_kwai.time, "sleep"):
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
        # Primeiro XML já tem 1 vídeo fixado e 1 vídeo não fixado na faixa segura
        xml = """
        <hierarchy>
          <node resource-id="com.kwai.video.basis:id/id_home_bottom_tab_me" bounds="[576,1180][720,1280]" />
          <node resource-id="com.kwai.video.basis_extension:id/thumb" bounds="[10,360][230,680]" />
          <node resource-id="com.kwai.video.basis_extension:id/top_label" text="Fixado" bounds="[20,370][120,400]" />
          <node resource-id="com.kwai.video.basis_extension:id/thumb" bounds="[245,360][465,680]" />
        </hierarchy>
        """
        dev.xml_queue = [xml]

        with (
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


if __name__ == "__main__":
    unittest.main()
