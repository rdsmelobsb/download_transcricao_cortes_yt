import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import manifesto


class TestManifestoRetry(unittest.TestCase):
    def test_salvar_faz_retry_apos_permission_error_e_conclui_na_terceira_tentativa(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_dir = Path(tmpdir)
            manifesto_file = temp_dir / "tarefas_corte.json"
            payload = [{"id": "2mx4eUMTPaw_2", "status": manifesto.STATUS_AGUARDANDO_EDICAO}]
            real_replace = os.replace
            chamadas = {"n": 0}

            def replace_instavel(src, dst):
                chamadas["n"] += 1
                if chamadas["n"] <= 2:
                    raise PermissionError(13, "Acesso negado")
                return real_replace(src, dst)

            with patch.object(manifesto, "TEMP_DIR", temp_dir), \
                 patch.object(manifesto, "MANIFESTO_FILE", manifesto_file), \
                 patch.object(manifesto.os, "replace", side_effect=replace_instavel) as mock_replace, \
                 patch.object(manifesto.time, "sleep") as mock_sleep:
                manifesto.salvar(payload)

            self.assertEqual(mock_replace.call_count, 3)
            sleeps = [round(c.args[0], 4) for c in mock_sleep.call_args_list]
            self.assertEqual(sleeps, [0.2, 0.4])
            self.assertEqual(
                json.loads(manifesto_file.read_text(encoding="utf-8")),
                payload,
            )
            self.assertFalse(manifesto_file.with_suffix(".json.tmp").exists())

    def test_salvar_propaga_permission_error_apos_esgotar_tentativas(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_dir = Path(tmpdir)
            manifesto_file = temp_dir / "tarefas_corte.json"
            payload = [{"id": "abc_1", "status": manifesto.STATUS_PENDENTE}]

            with patch.object(manifesto, "TEMP_DIR", temp_dir), \
                 patch.object(manifesto, "MANIFESTO_FILE", manifesto_file), \
                 patch.object(
                     manifesto.os,
                     "replace",
                     side_effect=PermissionError(13, "Acesso negado"),
                 ) as mock_replace, \
                 patch.object(manifesto.time, "sleep") as mock_sleep:
                with self.assertRaises(PermissionError):
                    manifesto.salvar(payload)

            self.assertEqual(mock_replace.call_count, 6)
            sleeps = [round(c.args[0], 4) for c in mock_sleep.call_args_list]
            self.assertEqual(sleeps, [0.2, 0.4, 0.6, 0.8, 1.0])

    def test_salvar_faz_retry_em_oserror_transitorio(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_dir = Path(tmpdir)
            manifesto_file = temp_dir / "tarefas_corte.json"
            payload = [{"id": "csw4sRHpbc4_1", "status": manifesto.STATUS_AGUARDANDO_EDICAO}]
            real_replace = os.replace
            chamadas = {"n": 0}

            def replace_com_oserror(src, dst):
                chamadas["n"] += 1
                if chamadas["n"] == 1:
                    raise OSError(32, "Arquivo em uso por outro processo")
                return real_replace(src, dst)

            with patch.object(manifesto, "TEMP_DIR", temp_dir), \
                 patch.object(manifesto, "MANIFESTO_FILE", manifesto_file), \
                 patch.object(manifesto.os, "replace", side_effect=replace_com_oserror) as mock_replace, \
                 patch.object(manifesto.time, "sleep") as mock_sleep:
                manifesto.salvar(payload)

            self.assertEqual(mock_replace.call_count, 2)
            sleeps = [round(c.args[0], 4) for c in mock_sleep.call_args_list]
            self.assertEqual(sleeps, [0.2])
            self.assertEqual(
                json.loads(manifesto_file.read_text(encoding="utf-8")),
                payload,
            )

    def test_salvar_videos_vetados_tambem_faz_retry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            vetados_file = Path(tmpdir) / "videos_vetados.json"
            dados = {"vid123": {"video_id": "vid123", "motivo": "teste"}}
            real_replace = os.replace
            chamadas = {"n": 0}

            def replace_instavel(src, dst):
                chamadas["n"] += 1
                if chamadas["n"] == 1:
                    raise PermissionError(13, "Acesso negado")
                return real_replace(src, dst)

            with patch.object(manifesto.os, "replace", side_effect=replace_instavel) as mock_replace, \
                 patch.object(manifesto.time, "sleep") as mock_sleep:
                manifesto.salvar_videos_vetados(dados, vetados_file=vetados_file)

            self.assertEqual(mock_replace.call_count, 2)
            sleeps = [round(c.args[0], 4) for c in mock_sleep.call_args_list]
            self.assertEqual(sleeps, [0.2])
            self.assertEqual(
                json.loads(vetados_file.read_text(encoding="utf-8")),
                dados,
            )


if __name__ == "__main__":
    unittest.main()
