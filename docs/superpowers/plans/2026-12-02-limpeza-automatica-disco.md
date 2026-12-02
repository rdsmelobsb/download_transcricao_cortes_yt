# Limpeza Automática de Disco nos Pipelines Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automatizar a remoção segura de vídeos originais já processados em `temp/`, cortes já publicados/encerrados em `cortes_prontos/` e temporários internos ao fim de cada execução de `pipeline_youtube.py` e `pipeline_kwai.py`.

**Architecture:** Um módulo centralizado `limpeza.py` encapsula as três rotinas de limpeza (originais, cortes prontos, temporários internos) com suporte a `--simular` e CLI avulsa. `render_longo.py` e `publicar_youtube.py` ganham `try/finally` para eliminar vazamentos na origem, `gerador_srt.py` passa a tolerar `temp/` sem vídeos, e ambos os pipelines invocam `limpeza.py` como etapa final.

**Tech Stack:** Python 3 (venv local `.\venv\Scripts\python.exe`), biblioteca padrão (`pathlib`, `argparse`, `datetime`, `os`, `unittest`), `manifesto.py` (escrita atômica com `.manifesto.lock`).

**Spec:** [docs/superpowers/specs/2026-12-02-limpeza-automatica-disco-design.md](file:///c:/Users/RafaelMelo-MGInfo/Documents/canal_cortes/download_transcricao_cortes_yt/docs/superpowers/specs/2026-12-02-limpeza-automatica-disco-design.md)

## Global Constraints

- Preservar 100% dos registros em `temp/tarefas_corte.json` (apenas remover mídia em disco e registrar `arquivo_removido_em` + `motivo_remocao` via `manifesto.atualizar_campos(...)`).
- Preservar todos os arquivos `.srt` em `temp/`, `historico_downloads.txt`, `historico_srt_analisados.txt`, relatórios `.md` e caches de vinheta (`temp/norm_abertura_16x9.mp4`, `temp/norm_encerramento_16x9.mp4`, `temp/norm_selo_9x16.mp4`).
- Nunca deletar arquivos nem alterar o manifesto quando `simular=True` / `--simular`.
- Nunca usar novas dependências externas; todos os testes rodam via `.\venv\Scripts\python.exe -m unittest`.
- Preservar alterações locais não commitadas já existentes no workspace (`publicar_youtube.py` linha 41 `SCOPES`, `canais.json`, `prompts/`). Nunca usar `git add -A` nem `git push`.

## Review Focus

- **Arquivo bloqueado no Windows (`PermissionError`/`OSError`) durante `unlink`:** a limpeza deve registrar aviso, não derrubar o pipeline, continuar para os próximos arquivos e **não** gravar `arquivo_removido_em` para o item cuja remoção falhou (coberto nas Tasks 1 e 2).
- **Corte `renderizado` com arquivo ausente ou 0 bytes em `cortes_prontos/`:** indica falha silenciosa do FFmpeg; o vídeo original em `temp/` não deve ser deletado (coberto na Task 1).
- **Short legado publicado só no YouTube com `publicado_em` e `criado_em` ausentes ou inválidos:** a verificação de TTL de 7 dias não deve lançar `ValueError` nem apagar o arquivo por engano; deve preservá-lo (coberto na Task 2).
- **Vídeo longo `publicado` com apenas o `.mp4` ou apenas a `thumbnail_path` remanescente em disco:** o arquivo restante ainda deve ser removido sem erro (coberto na Task 2).
- **Lock ativo (< 3h) vs lock órfão (>= 3h) em `temp/.pipeline_youtube.lock` na execução avulsa de `limpeza.py`:** lock ativo sem `--ignorar-lock` pula temporários internos; lock órfão (>= 3h) permite a limpeza normalmente (coberto na Task 3).

---

## File Structure

- **Create:** `limpeza.py` — Lógica central de elegibilidade, remoção segura de originais/cortes/temporários e CLI.
- **Create:** `tests/test_limpeza.py` — Suíte `unittest` cobrindo `limpeza.py` e as integrações/proteções nos demais módulos.
- **Modify:** `gerador_srt.py:29-68,150-165` — Ignorar prefixos internos e encerrar com `exit 0` quando `temp/` não tiver vídeos.
- **Modify:** `render_longo.py:136-156,173-248` — `try/finally` para remover `lista_concat_longo.txt`, `gancho_*`, `intro_*.mp3`, `cartela_intro_*` e `conteudo_*`.
- **Modify:** `publicar_youtube.py:182-230,279-336` — `try/finally` para remover `norm_yt_*`, `concat_yt_*` e `yt_upload_*`.
- **Modify:** `pipeline_youtube.py:156-181` — Adicionar etapa final `7/7 Limpeza de Disco`.
- **Modify:** `pipeline_kwai.py:134-155` — Adicionar etapa final `3/3 Limpeza de Cortes Publicados`.

---

### Task 1: Módulo `limpeza.py` — Limpeza segura de vídeos originais em `temp/`

**Files:**
- Create: `limpeza.py`
- Create: `tests/test_limpeza.py`

**Interfaces:**
- Consumes: `manifesto.STATUS_PENDENTE`, `manifesto.STATUS_RENDERIZADO`, `manifesto.carregar()`.
- Produces (em `limpeza.py`):
  - `VIDEO_EXTS: set[str]` (`{".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv", ".m4v", ".mpg", ".mpeg", ".ts"}`)
  - `PREFIXOS_INTERNOS_TEMP: tuple[str, ...]` (`("corte_", "gancho_", "conteudo_", "cartela_intro_", "norm_", "yt_upload_")`)
  - `carregar_historico_srt(historico_file: Path = HISTORICO_SRT_FILE) -> set[str]`
  - `video_original_elegivel(video_path: Path, tarefas: list[dict[str, Any]], analisados_srt: set[str], base_dir: Path = BASE_DIR, output_dir: Path = OUTPUT_DIR) -> tuple[bool, str]`
  - `limpar_videos_originais(tarefas: list[dict[str, Any]], temp_dir: Path = TEMP_DIR, output_dir: Path = OUTPUT_DIR, base_dir: Path = BASE_DIR, historico_file: Path = HISTORICO_SRT_FILE, simular: bool = False) -> dict[str, Any]`
  - Retorno padrão de todas as rotinas `limpar_*`: `{"removidos": int, "bytes_liberados": int, "erros": int, "arquivos": list[str]}`

- [ ] **Step 1: Write the failing tests for original video cleanup**

Criar `tests/test_limpeza.py` com classe `TestLimpezaOriginais(unittest.TestCase)` usando `tempfile.TemporaryDirectory()` e cobrindo os 7 casos:

```python
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import limpeza
import manifesto


class TestLimpezaOriginais(unittest.TestCase):
    def _criar_ambiente(self, tmp: str):
        base = Path(tmp)
        temp_dir = base / "temp"
        out_dir = base / "cortes_prontos"
        temp_dir.mkdir()
        out_dir.mkdir()
        hist = base / "historico_srt_analisados.txt"
        return base, temp_dir, out_dir, hist

    def test_remove_original_analisado_com_cortes_renderizados_validos_e_mantem_srt(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, temp_dir, out_dir, hist = self._criar_ambiente(tmp)
            vid = temp_dir / "20261201_abc12345678_debate.mp4"
            srt = temp_dir / "20261201_abc12345678_debate.srt"
            corte = out_dir / "corte_abc12345678_1_vertical_tela_cheia_debate.mp4"
            vid.write_bytes(b"0" * 1024)
            srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nOi\n", encoding="utf-8")
            corte.write_bytes(b"1" * 512)
            hist.write_text(f"{srt.name}\n", encoding="utf-8")
            tarefas = [{
                "id": "abc12345678_1",
                "video_path": vid.name,
                "status": manifesto.STATUS_RENDERIZADO,
                "arquivo_final": f"cortes_prontos/{corte.name}",
            }]
            res = limpeza.limpar_videos_originais(
                tarefas, temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=False
            )
            self.assertEqual(res["removidos"], 1)
            self.assertEqual(res["bytes_liberados"], 1024)
            self.assertFalse(vid.exists())
            self.assertTrue(srt.exists())

    def test_remove_original_vetado_sem_tarefas_no_manifesto(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, temp_dir, out_dir, hist = self._criar_ambiente(tmp)
            vid = temp_dir / "20261201_vet12345678_coral.mp4"
            srt = temp_dir / "20261201_vet12345678_coral.srt"
            vid.write_bytes(b"0" * 2048)
            srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nCoral\n", encoding="utf-8")
            hist.write_text(f"{srt.name}\n", encoding="utf-8")
            res = limpeza.limpar_videos_originais(
                [], temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=False
            )
            self.assertEqual(res["removidos"], 1)
            self.assertFalse(vid.exists())
            self.assertTrue(srt.exists())

    def test_preserva_original_nao_analisado_ou_com_tarefa_pendente(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, temp_dir, out_dir, hist = self._criar_ambiente(tmp)
            v_novo = temp_dir / "20261202_nov12345678_novo.mp4"
            v_pend = temp_dir / "20261202_pen12345678_pend.mp4"
            v_novo.write_bytes(b"0" * 100)
            v_pend.write_bytes(b"0" * 100)
            hist.write_text("20261202_pen12345678_pend.srt\n", encoding="utf-8")
            tarefas = [{"id": "pen12345678_1", "video_path": v_pend.name, "status": manifesto.STATUS_PENDENTE}]
            res = limpeza.limpar_videos_originais(
                tarefas, temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=False
            )
            self.assertEqual(res["removidos"], 0)
            self.assertTrue(v_novo.exists())
            self.assertTrue(v_pend.exists())

    def test_preserva_original_se_corte_renderizado_ausente_ou_vazio_0_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, temp_dir, out_dir, hist = self._criar_ambiente(tmp)
            v_zero = temp_dir / "20261202_zer12345678_zero.mp4"
            v_miss = temp_dir / "20261202_mis12345678_miss.mp4"
            v_zero.write_bytes(b"0" * 100)
            v_miss.write_bytes(b"0" * 100)
            (out_dir / "corte_zer12345678_1_v.mp4").write_bytes(b"")
            hist.write_text("20261202_zer12345678_zero.srt\n20261202_mis12345678_miss.srt\n", encoding="utf-8")
            tarefas = [
                {"id": "zer12345678_1", "video_path": v_zero.name, "status": manifesto.STATUS_RENDERIZADO, "arquivo_final": "cortes_prontos/corte_zer12345678_1_v.mp4"},
                {"id": "mis12345678_1", "video_path": v_miss.name, "status": manifesto.STATUS_RENDERIZADO, "arquivo_final": "cortes_prontos/corte_mis12345678_1_v.mp4"},
            ]
            res = limpeza.limpar_videos_originais(
                tarefas, temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=False
            )
            self.assertEqual(res["removidos"], 0)
            self.assertTrue(v_zero.exists())
            self.assertTrue(v_miss.exists())

    def test_simular_nao_deleta_e_permission_error_nao_aborta(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, temp_dir, out_dir, hist = self._criar_ambiente(tmp)
            v1 = temp_dir / "20261201_sim12345678_a.mp4"
            v2 = temp_dir / "20261201_sim22345678_b.mp4"
            v1.write_bytes(b"0" * 500)
            v2.write_bytes(b"0" * 700)
            hist.write_text("20261201_sim12345678_a.srt\n20261201_sim22345678_b.srt\n", encoding="utf-8")
            res_sim = limpeza.limpar_videos_originais(
                [], temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=True
            )
            self.assertEqual(res_sim["removidos"], 2)
            self.assertEqual(res_sim["bytes_liberados"], 1200)
            self.assertTrue(v1.exists() and v2.exists())

            orig_unlink = Path.unlink
            def unlink_falha_v1(self_path, *a, **kw):
                if self_path.name == v1.name:
                    raise PermissionError("locked")
                return orig_unlink(self_path, *a, **kw)

            with patch.object(Path, "unlink", autospec=True, side_effect=unlink_falha_v1):
                res_err = limpeza.limpar_videos_originais(
                    [], temp_dir=temp_dir, output_dir=out_dir, base_dir=base, historico_file=hist, simular=False
                )
            self.assertEqual(res_err["removidos"], 1)
            self.assertEqual(res_err["erros"], 1)
            self.assertTrue(v1.exists())
            self.assertFalse(v2.exists())
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m unittest tests.test_limpeza.TestLimpezaOriginais -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'limpeza'`

- [ ] **Step 3: Implement original video cleanup in `limpeza.py`**

Implementar em `limpeza.py`:
- Constantes `BASE_DIR`, `TEMP_DIR`, `OUTPUT_DIR`, `HISTORICO_SRT_FILE`, `VIDEO_EXTS`, `PREFIXOS_INTERNOS_TEMP`.
- Helper `_remover_arquivo_seguro(caminho: Path, simular: bool) -> tuple[bool, int, Optional[str]]`: mede `st_size`, só chama `unlink()` se `not simular`, captura `OSError`/`PermissionError` retornando `(False, 0, str(e))`.
- Helper `_localizar_midia_tarefa(tarefa: dict[str, Any], base_dir: Path, output_dir: Path) -> Optional[Path]` usando `arquivo_final` ou fallback `output_dir.glob(f"corte_{id}_*.mp4")`.
- `carregar_historico_srt(historico_file: Path = HISTORICO_SRT_FILE) -> set[str]`.
- `video_original_elegivel(video_path: Path, tarefas: list[dict[str, Any]], analisados_srt: set[str], base_dir: Path = BASE_DIR, output_dir: Path = OUTPUT_DIR) -> tuple[bool, str]`:
  - Verifica se `video_path.with_suffix(".srt").name` está em `analisados_srt`.
  - Filtra tarefas com `t.get("video_path") == video_path.name`.
  - Se alguma estiver com `status == manifesto.STATUS_PENDENTE` → `(False, "possui_corte_pendente")`.
  - Para cada tarefa com `status == manifesto.STATUS_RENDERIZADO`, exige que `_localizar_midia_tarefa(...)` exista e tenha `stat().st_size > 0`; caso contrário → `(False, "corte_renderizado_invalido")`.
  - Caso contrário → `(True, "processado")`.
- `limpar_videos_originais(...) -> dict[str, Any]`: percorre arquivos em `temp_dir` cuja extensão está em `VIDEO_EXTS` e nome não inicia com `PREFIXOS_INTERNOS_TEMP`, aplica `video_original_elegivel` e `_remover_arquivo_seguro`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m unittest tests.test_limpeza.TestLimpezaOriginais -v`  
Expected: PASS (5 tests OK)

- [ ] **Step 5: Commit**

```bash
git add limpeza.py tests/test_limpeza.py
git commit -m "feat(limpeza): adicionar limpeza segura de videos originais em temp"
```

---

### Task 2: Módulo `limpeza.py` — Limpeza de cortes publicados, expirados e descartados em `cortes_prontos/`

**Files:**
- Modify: `limpeza.py`
- Modify: `tests/test_limpeza.py`

**Interfaces:**
- Consumes: `_remover_arquivo_seguro`, `_localizar_midia_tarefa` (Task 1), `manifesto.STATUS_PUBLICADO`, `manifesto.STATUS_EXPIRADO`, `manifesto.STATUS_DESCARTADO`, `manifesto.agora_iso`, `manifesto.atualizar_campos`.
- Produces (em `limpeza.py`):
  - `MAX_DIAS_AGUARDANDO_KWAI_PADRAO: int = 7`
  - `corte_elegivel_remocao(tarefa: dict[str, Any], agora: Optional[datetime] = None, max_dias_aguardando_kwai: int = MAX_DIAS_AGUARDANDO_KWAI_PADRAO) -> tuple[bool, str]`
  - `limpar_cortes_prontos(tarefas: list[dict[str, Any]], output_dir: Path = OUTPUT_DIR, base_dir: Path = BASE_DIR, simular: bool = False, max_dias_aguardando_kwai: int = MAX_DIAS_AGUARDANDO_KWAI_PADRAO, agora: Optional[datetime] = None, atualizar_manifesto_fn: Optional[Callable[[dict[str, dict[str, Any]]], int]] = None) -> dict[str, Any]`

- [ ] **Step 1: Write the failing tests for `cortes_prontos/` cleanup**

Adicionar `TestLimpezaCortesProntos(unittest.TestCase)` em `tests/test_limpeza.py` cobrindo:
1. `test_remove_short_publicado_youtube_e_kwai_e_atualiza_manifesto`: Short com `status="publicado"` e `publicado_kwai=True` → apaga `.mp4` e chama `atualizar_manifesto_fn` com `arquivo_removido_em` e `motivo_remocao="publicado_youtube_e_kwai"`.
2. `test_preserva_short_apenas_uma_plataforma_dentro_da_janela`: Short só YT (3 dias atrás) e Short só Kwai (`status="renderizado"`, `publicado_kwai=True`) → ambos preservados (`removidos == 0`).
3. `test_remove_short_apenas_youtube_apos_7_dias_e_preserva_legado_sem_data`: Short só YT com `publicado_em` há 8 dias → removido com `motivo_remocao="expirado_fila_kwai"`; Short só YT legado com `publicado_em="invalido"` e sem `criado_em` → preservado sem erro.
4. `test_remove_longo_publicado_com_thumbnail_e_quando_so_thumbnail_restou`: Longo `publicado` com `.mp4` + `.jpg` → remove os dois (`removidos == 2`); Longo `publicado` onde só a `.jpg` existe em disco → remove a `.jpg` (`removidos == 1`) sem erro.
5. `test_remove_expirado_timing_e_descartado_afinidade`: tarefas com `STATUS_EXPIRADO` e `STATUS_DESCARTADO` têm seus `.mp4` removidos.
6. `test_simular_nao_deleta_nem_atualiza_manifesto_e_permission_error_nao_marca_removido`: em `simular=True`, arquivos ficam e `atualizar_manifesto_fn` não é chamado; quando `unlink` lança `PermissionError`, `erros == 1` e o ID não entra no `updates_by_id` enviado para `atualizar_manifesto_fn`.

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m unittest tests.test_limpeza.TestLimpezaCortesProntos -v`  
Expected: FAIL with `AttributeError: module 'limpeza' has no attribute 'limpar_cortes_prontos'`

- [ ] **Step 3: Implement `corte_elegivel_remocao` and `limpar_cortes_prontos` in `limpeza.py`**

Regras exatas:
- `corte_elegivel_remocao(tarefa, agora=None, max_dias_aguardando_kwai=7) -> tuple[bool, str]`:
  - `status = tarefa.get("status")`
  - `eh_longo = tarefa.get("tipo") == "longo"`
  - Se `status in (manifesto.STATUS_EXPIRADO, manifesto.STATUS_DESCARTADO)` → `(True, status)`.
  - Se `eh_longo and status == manifesto.STATUS_PUBLICADO` → `(True, "longo_publicado_youtube")`.
  - Se `not eh_longo and status == manifesto.STATUS_PUBLICADO`:
    - Se `bool(tarefa.get("publicado_kwai", False))` → `(True, "publicado_youtube_e_kwai")`.
    - Se `max_dias_aguardando_kwai > 0`: parseia `tarefa.get("publicado_em")` (fallback `tarefa.get("criado_em")`) com `datetime.fromisoformat(...)` dentro de `try/except (TypeError, ValueError)`. Se data válida e `(agora - dt).total_seconds() / 86400.0 > max_dias_aguardando_kwai` → `(True, "expirado_fila_kwai")`.
  - Caso contrário → `(False, "ativo")`.
- `limpar_cortes_prontos(...)`:
  - Para cada tarefa elegível, coleta os caminhos existentes: mídia via `_localizar_midia_tarefa(...)` e thumbnail via `base_dir / tarefa["thumbnail_path"]` (se existir).
  - Pula se nenhum arquivo existir em disco.
  - Remove cada arquivo via `_remover_arquivo_seguro`. Só adiciona `{tid: {"arquivo_removido_em": manifesto.agora_iso(), "motivo_remocao": motivo}}` em `updates` se `not simular` e todos os arquivos existentes daquela tarefa foram removidos sem erro.
  - Ao final, se `updates`, chama `(atualizar_manifesto_fn or manifesto.atualizar_campos)(updates)`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m unittest tests.test_limpeza -v`  
Expected: PASS (11 tests OK)

- [ ] **Step 5: Commit**

```bash
git add limpeza.py tests/test_limpeza.py
git commit -m "feat(limpeza): adicionar limpeza de cortes publicados, longos e expirados"
```

---

### Task 3: Módulo `limpeza.py` — Temporários internos, respeito a lockfile e CLI

**Files:**
- Modify: `limpeza.py`
- Modify: `tests/test_limpeza.py`

**Interfaces:**
- Consumes: `limpar_videos_originais` (Task 1), `limpar_cortes_prontos` (Task 2), `_remover_arquivo_seguro` (Task 1).
- Produces (em `limpeza.py`):
  - `CACHES_PRESERVADOS_TEMP: set[str]` (`{"norm_abertura_16x9.mp4", "norm_encerramento_16x9.mp4", "norm_selo_9x16.mp4"}`)
  - `PADROES_TEMPORARIOS_TEMP: tuple[str, ...]` (`("gancho_*.mp4", "conteudo_*.mp4", "cartela_intro_*.mp4", "intro_*.mp3", "frame_cartela_intro_*.png", "lista_concat_longo.txt", "yt_upload_*.mp4", "norm_yt_*.mp4", "concat_yt_*.txt")`)
  - `pipeline_youtube_ativo(lock_file: Path = YOUTUBE_LOCK_FILE, max_idade_seg: int = 3 * 3600, agora_ts: Optional[float] = None) -> bool`
  - `limpar_temporarios_internos(temp_dir: Path = TEMP_DIR, simular: bool = False, ignorar_lock: bool = False, lock_file: Optional[Path] = None) -> dict[str, Any]`
  - `executar_limpeza(simular: bool = False, somente_originais: bool = False, somente_cortes: bool = False, somente_temporarios: bool = False, max_dias_kwai: int = MAX_DIAS_AGUARDANDO_KWAI_PADRAO, ignorar_lock: bool = False) -> dict[str, dict[str, Any]]`
  - `main(argv: Optional[list[str]] = None) -> None` (CLI com flags `--simular`, `--somente-originais`, `--somente-cortes`, `--somente-temporarios`, `--max-dias-kwai`, `--ignorar-lock`)

- [ ] **Step 1: Write the failing tests for internal temps, lock behavior, and CLI**

Adicionar `TestLimpezaTemporariosECli(unittest.TestCase)` em `tests/test_limpeza.py` cobrindo:
1. `test_remove_sobras_temporarias_e_preserva_caches_srt_json_e_originais`: cria em `temp_dir` arquivos de todos os `PADROES_TEMPORARIOS_TEMP` + `norm_abertura_16x9.mp4`, `norm_encerramento_16x9.mp4`, `norm_selo_9x16.mp4`, `video.srt`, `tarefas_corte.json`, `20261202_abc12345678_orig.mp4` → remove exatamente os 9 temporários e preserva os demais.
2. `test_lock_ativo_pula_temporarios_mas_lock_orfao_e_ignorar_lock_permitem`: cria `.pipeline_youtube.lock` recente → `limpar_temporarios_internos(..., ignorar_lock=False)` retorna `removidos == 0`; com `ignorar_lock=True` remove; com `os.utime` ajustando o lock para 4h atrás e `ignorar_lock=False`, também remove.
3. `test_cli_somente_cortes_e_simular_chamam_apenas_rotinas_esperadas`: testa `limpeza.main(["--somente-cortes", "--simular"])` via mock de `executar_limpeza` verificando argumentos exatos (`simular=True, somente_cortes=True, somente_originais=False, somente_temporarios=False`).

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m unittest tests.test_limpeza.TestLimpezaTemporariosECli -v`  
Expected: FAIL with `AttributeError: module 'limpeza' has no attribute 'limpar_temporarios_internos'`

- [ ] **Step 3: Implement `pipeline_youtube_ativo`, `limpar_temporarios_internos`, `executar_limpeza` and `main` in `limpeza.py`**

Implementar em `limpeza.py`:
- `pipeline_youtube_ativo`: retorna `True` se `lock_file.exists()` e `(agora_ts - lock_file.stat().st_mtime) < max_idade_seg`.
- `limpar_temporarios_internos`: se `not ignorar_lock and pipeline_youtube_ativo(lock_alvo)` imprime aviso e retorna contadores zerados; senão varre `PADROES_TEMPORARIOS_TEMP` em `temp_dir`, ignora `CACHES_PRESERVADOS_TEMP`, e remove via `_remover_arquivo_seguro`.
- `executar_limpeza`: se nenhuma flag `--somente-*` for `True`, executa as 3 categorias (`originais`, `cortes`, `temporarios`); caso contrário executa apenas as marcadas e imprime resumo formatado em MB/GB.
- `main`: `argparse.ArgumentParser` com `--simular`, `--somente-originais`, `--somente-cortes`, `--somente-temporarios`, `--max-dias-kwai` (int, default 7), `--ignorar-lock`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m unittest tests.test_limpeza -v`  
Expected: PASS (14 tests OK)

- [ ] **Step 5: Commit**

```bash
git add limpeza.py tests/test_limpeza.py
git commit -m "feat(limpeza): adicionar varredura de temporarios internos, lock check e CLI"
```

---

### Task 4: Resiliência em `gerador_srt.py` para `temp/` vazio e prefixos internos

**Files:**
- Modify: `gerador_srt.py:1-68,150-165`
- Modify: `tests/test_limpeza.py`

**Interfaces:**
- Consumes: nada novo externo.
- Produces (em `gerador_srt.py`):
  - `PREFIXOS_IGNORADOS: tuple[str, ...]` (`("corte_", "gancho_", "conteudo_", "cartela_intro_", "norm_", "yt_upload_")`)
  - `encontrar_videos_pendentes(pasta_script: Path) -> list[Path]` retornando `[]` (sem `FileNotFoundError`) quando não houver vídeos originais.

- [ ] **Step 1: Write the failing tests for `gerador_srt.py`**

Adicionar `TestGeradorSrtResiliencia(unittest.TestCase)` em `tests/test_limpeza.py`:
1. `test_encontrar_videos_pendentes_retorna_vazio_sem_erro_quando_temp_esta_sem_videos`: cria `temp/` vazio e chama `gerador_srt.encontrar_videos_pendentes(base)` → espera `[]` (não levanta `FileNotFoundError`).
2. `test_encontrar_videos_pendentes_ignora_prefixos_internos`: cria em `temp/` `norm_selo_9x16.mp4`, `gancho_x.mp4`, `conteudo_x.mp4`, `cartela_intro_x.mp4`, `yt_upload_x.mp4`, `corte_x.mp4` e `20261202_abc12345678_real.mp4` → retorna lista contendo apenas `20261202_abc12345678_real.mp4`.

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m unittest tests.test_limpeza.TestGeradorSrtResiliencia -v`  
Expected: FAIL (`FileNotFoundError` no primeiro teste e inclusão dos arquivos internos no segundo)

- [ ] **Step 3: Update `gerador_srt.py`**

- Definir `PREFIXOS_IGNORADOS = ("corte_", "gancho_", "conteudo_", "cartela_intro_", "norm_", "yt_upload_")`.
- Em `encontrar_videos_pendentes` (linhas 49-67): trocar `not p.name.lower().startswith("corte_")` por `not p.name.lower().startswith(PREFIXOS_IGNORADOS)` e remover o `if not todos_videos: raise FileNotFoundError(...)`, retornando `pendentes` (`[]`).
- Em `main()` (linha 156): ajustar a mensagem quando `not videos_para_processar` para `"✅ Nenhum vídeo pendente de transcrição em 'temp/'."` e encerrar com `sys.exit(0)`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m unittest tests.test_limpeza.TestGeradorSrtResiliencia -v`  
Expected: PASS (2 tests OK)

- [ ] **Step 5: Commit**

```bash
git add gerador_srt.py tests/test_limpeza.py
git commit -m "fix(gerador_srt): tolerar pasta temp vazia e ignorar videos temporarios internos"
```

---

### Task 5: Higiene na origem (`try/finally`) em `render_longo.py` e `publicar_youtube.py`

**Files:**
- Modify: `render_longo.py:136-156,173-248`
- Modify: `publicar_youtube.py:182-230,279-336`
- Modify: `tests/test_limpeza.py`

**Interfaces:**
- Mantém todas as assinaturas públicas existentes de `render_longo.concatenar_videos`, `render_longo.renderizar_video_longo_com_metadados`, `publicar_youtube._anexar_selo_youtube_short` e `publicar_youtube.fazer_upload_corte`.
- **Atenção:** em `publicar_youtube.py`, preservar intacta a linha 41 (`SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]`).

- [ ] **Step 1: Write the failing tests for `try/finally` cleanup in `render_longo.py` and `publicar_youtube.py`**

Adicionar `TestHigieneTemporariosNaOrigem(unittest.TestCase)` em `tests/test_limpeza.py`:
1. `test_render_longo_remove_intermediarios_no_sucesso_e_no_erro_preservando_norm`: usando `temp_dir` isolado (`patch.object(render_longo, "TEMP_DIR", ...)` e `OUTPUT_DIR`), simula criação física de `gancho_*`, `intro_*.mp3`, `cartela_intro_*`, `conteudo_*` e `norm_abertura_16x9.mp4`; verifica que (a) no sucesso e (b) quando `concatenar_videos` levanta `RuntimeError("ffmpeg fail")`, todos os 4 intermediários são removidos enquanto `norm_abertura_16x9.mp4` permanece.
2. `test_concatenar_videos_remove_lista_txt_mesmo_com_erro_ffmpeg`: cria `temp_dir` isolado, mocka `subprocess.run` para lançar `subprocess.CalledProcessError` e garante que `lista_concat_longo.txt` não fica em disco.
3. `test_publicar_youtube_remove_yt_upload_mesmo_quando_upload_falha`: cria `yt_upload_abc_1.mp4` temporário em `temp_dir`, mocka `_anexar_selo_youtube_short` retornando `(yt_upload_path, True)` e `youtube.videos().insert(...).next_chunk` levantando `RuntimeError("quotaExceeded")` → garante que `yt_upload_abc_1.mp4` é apagado no `finally`.
4. `test_anexar_selo_youtube_remove_norm_yt_e_concat_txt_se_ffmpeg_falhar`: mocka `subprocess.run` criando `norm_yt_abc_1.mp4` na primeira chamada e lançando `CalledProcessError` na concatenação → garante que `norm_yt_abc_1.mp4` e `concat_yt_abc_1.txt` são removidos no `finally`.

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m unittest tests.test_limpeza.TestHigieneTemporariosNaOrigem -v`  
Expected: FAIL (arquivos intermediários permanecem em disco)

- [ ] **Step 3: Add `try/finally` cleanup in `render_longo.py` and `publicar_youtube.py`**

- Em `render_longo.py`:
  - `concatenar_videos`: envolver o `subprocess.run` em `try/finally` removendo `txt_concat` com `unlink(missing_ok=True)` dentro de `try/except OSError`.
  - `renderizar_video_longo_com_metadados`: rastrear em `temporarios_execucao: list[Path]` os caminhos criados naquela execução (`gancho_path`, `audio_intro`, `video_intro`, `bloco_principal`) — nunca incluir `vinheta_norm` (`norm_*`) — e removê-los em bloco `finally` com `unlink(missing_ok=True)` protegido por `try/except OSError`.
- Em `publicar_youtube.py`:
  - `_anexar_selo_youtube_short`: envolver criação/concatenação em `try/finally` garantindo remoção de `short_norm` e `lista_txt` mesmo em falha.
  - `fazer_upload_corte`: envolver `MediaFileUpload` + loop `request.next_chunk()` em `try/finally` garantindo remoção de `caminho_upload` quando `eh_temp_yt` é `True`, mesmo em exceção.

- [ ] **Step 4: Run full test suite to verify new and existing tests pass**

Run: `.\venv\Scripts\python.exe -m unittest discover -s tests -v`  
Expected: PASS (44+ tests OK, incluindo `test_render_longo_metadados.py` e `test_publicar_youtube_seo.py`)

- [ ] **Step 5: Commit**

```bash
git add render_longo.py publicar_youtube.py tests/test_limpeza.py
git commit -m "fix(render,youtube): limpar arquivos temporarios em try/finally"
```

---

### Task 6: Integração em `pipeline_youtube.py` e `pipeline_kwai.py` + validação dry-run real

**Files:**
- Modify: `pipeline_youtube.py:1-15,115-172`
- Modify: `pipeline_kwai.py:1-15,122-146`
- Modify: `tests/test_limpeza.py`

**Interfaces:**
- Consumes: CLI de `limpeza.py` (`--ignorar-lock`, `--simular`, `--somente-cortes`).
- Produces:
  - `pipeline_youtube.py`: etapa final `7/7 Limpeza de Disco` executando `[py, "limpeza.py", "--ignorar-lock"]` (+ `"--simular"` quando `args.simular=True`), após `curadoria_longos.py` e `publicar_youtube.py`.
  - `pipeline_kwai.py`: etapa final `3/3 Limpeza de Cortes Publicados` executando `[py, "limpeza.py", "--somente-cortes"]`, após `publicar_kwai.py` e `avaliar_metricas_kwai.py`.

- [ ] **Step 1: Write the failing tests for pipeline wiring**

Adicionar `TestIntegracaoPipelines(unittest.TestCase)` em `tests/test_limpeza.py`:
1. `test_pipeline_youtube_executa_limpeza_como_ultima_etapa_com_e_sem_simular`: mocka `_adquirir_lock=True`, `_liberar_lock`, `_executar_etapa` (capturando `cmd`s), `sys.argv = ["pipeline_youtube.py"]` → verifica que a última chamada contém `"limpeza.py"` e `"--ignorar-lock"`, sem `"--simular"`, e vem depois de `"curadoria_longos.py"` e `"publicar_youtube.py"`; repete com `sys.argv = ["pipeline_youtube.py", "--simular"]` verificando que `"--simular"` também é repassado à `limpeza.py`.
2. `test_pipeline_kwai_executa_limpeza_somente_cortes_como_ultima_etapa`: mocka `_adquirir_lock=True`, `_liberar_lock`, `_aguardar_pipeline_youtube`, `_executar_etapa` (capturando `cmd`s), `sys.argv = ["pipeline_kwai.py"]` → verifica que a última chamada contém `"limpeza.py"` e `"--somente-cortes"`.

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m unittest tests.test_limpeza.TestIntegracaoPipelines -v`  
Expected: FAIL (última etapa ainda é `publicar_youtube.py` / `avaliar_metricas_kwai.py`)

- [ ] **Step 3: Wire `limpeza.py` into `pipeline_youtube.py` and `pipeline_kwai.py`**

- Em `pipeline_youtube.py`: atualizar docstring e numerar etapas `1/7`..`7/7`, adicionando ao final do bloco `try` (após `publicar_youtube.py`):
  - `cmd_limpeza = [py, "limpeza.py", "--ignorar-lock"]` (+ `cmd_limpeza.append("--simular")` se `args.simular`)
  - `_executar_etapa("7/7 Limpeza de Disco (originais processados, cortes finalizados e temporários)", cmd_limpeza, log_file)`
- Em `pipeline_kwai.py`: atualizar docstring e numerar etapas `1/3`..`3/3`, adicionando ao final do bloco `try` (após a etapa de métricas):
  - `_executar_etapa("3/3 Limpeza de Cortes Publicados (YouTube + Kwai)", [py, "limpeza.py", "--somente-cortes"], log_file)`

- [ ] **Step 4: Run full test suite and real dry-run validation**

Run: `.\venv\Scripts\python.exe -m unittest discover -s tests -v`  
Expected: PASS (todos os testes OK)

Run: `.\venv\Scripts\python.exe limpeza.py --simular`  
Expected: Exit 0, exibe resumo real de quantos arquivos e GB seriam liberados em `temp/` (originais + temporários) e `cortes_prontos/` sem deletar nada ainda.

- [ ] **Step 5: Commit**

```bash
git add pipeline_youtube.py pipeline_kwai.py tests/test_limpeza.py
git commit -m "feat(pipelines): integrar limpeza automatica de disco ao fim dos pipelines YouTube e Kwai"
```

---

## Pós-Implementação (Limpeza Retroativa Opcional sob Confirmação)

Após validar o relatório do `.\venv\Scripts\python.exe limpeza.py --simular`, perguntar ao usuário se deseja rodar `.\venv\Scripts\python.exe limpeza.py` imediatamente para liberar o backlog atual (~25 GB) e lembrar o usuário de executar `git push origin main` manualmente no CMD.
