# Blindagem Editorial (Etapa 4 → 5.5), Blacklist Cultural e Remoção de `QMGpshTYIfI` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fechar a fuga editorial entre `analisar_srt.py` (Etapa 4) e `curadoria_longos.py` (Etapa 5.5), bloquear pautas culturais/literárias antes do download e remover o vídeo fora de nicho `QMGpshTYIfI` do YouTube e da agenda.

**Architecture:** Um registro dedicado em `temp/videos_vetados.json` gerido por `manifesto.py` conecta os vetos da Etapa 4 à Etapa 5.5 sem poluir `temp/tarefas_corte.json`. `curadoria_longos.py` passa a verificar vetos/cortes descartados antes do processamento e a impor um portão próprio `>= 85/100` (*fail-closed*). `download.py` aplica uma blacklist cultural padrão com fronteira de início de palavra combinada a `canais.json`, e `publicar_youtube.py` ganha `--remover-video` para deletar vídeos na API saneando manifesto e slot.

**Tech Stack:** Python 3.15.1 (`.\venv\Scripts\python.exe`), `unittest`, `yt-dlp`, `google-genai`, `google-api-python-client`, Windows PowerShell 5.1.

**Spec:** [docs/superpowers/specs/2026-12-06-blindagem-editorial-longos-design.md](file:///c:/Users/RafaelMelo-MGInfo/Documents/canal_cortes/download_transcricao_cortes_yt/docs/superpowers/specs/2026-12-06-blindagem-editorial-longos-design.md)

## Global Constraints

- Manter 100% compatibilidade com `venv` Python 3.15.1 sem adicionar dependências externas.
- Não gravar registros sintéticos de veto dentro de `temp/tarefas_corte.json`.
- Preservar `temp/videos_vetados.json` nas rotinas de `limpeza.py`.
- Preservar mensagens de log exigidas pelos testes existentes em `tests/test_curadoria_longos_otimizacao.py` (`"nenhum vídeo original elegível"`, `"inferior ao mínimo de 10 min"`, `"curadoria de longos concluída"`, `"google.genai"`).
- `curadoria_longos.py` deve operar em modo *fail-closed*: ausência de `nota_afinidade`, `vetado=True`, `nota_afinidade < min_afinidade` ou `categoria_editorial == "FORA_DO_NICHO"` bloqueiam a renderização.
- Seguir TDD estrito em todas as tarefas e nunca executar `git push`.

## Review Focus

- `temp/videos_vetados.json` ausente/vazio ou lookup alternando `.srt` e `.mp4` (Task 1).
- `limpeza.limpar_temporarios_internos` preservando `temp/videos_vetados.json` enquanto remove sobras temporárias (Task 1).
- Gemini retornando `{"vetado": true}` sem `start_hhmmss`/`end_hhmmss`, omitindo `nota_afinidade`, retornando `FORA_DO_NICHO` com nota alta, ou executando com `--simular` (Task 2).
- Falsos positivos por substring em `download.py` (`"arte"` não pode bloquear `"parte"`/`"carteira"`), mantendo bloqueio em plurais e acentos (`"livro"`/`"livros"`, `"exposição"`, `"música"`, `"romance"`, `"literatura"`) (Task 3).
- YouTube Data API retornando HTTP 404/`videoNotFound` na remoção (avisa e saneia manifesto/slot) vs HTTP 500/403 (aborta sem tocar no manifesto) (Task 4).

---

### Task 1: Registro Dedicado de Vetos (`manifesto.py`) e Integração na Etapa 4 (`analisar_srt.py`)

**Files:**
- Modify: `manifesto.py`
- Modify: `analisar_srt.py`
- Test: `tests/test_portao_editorial_vetos.py`

**Interfaces:**
- Produces em `manifesto.py`: `VIDEOS_VETADOS_FILE`, `carregar_videos_vetados`, `salvar_videos_vetados`, `registrar_video_vetado`, `remover_video_vetado`, `video_esta_vetado`.
- Produces em `analisar_srt.py`: `atualizar_veto_editorial_video(video_path, cortes_gerados, min_afinidade)`.

- [ ] **Step 1: Escrever os testes que falham em `tests/test_portao_editorial_vetos.py`**
- [ ] **Step 2: Rodar `.\venv\Scripts\python.exe -m unittest tests.test_portao_editorial_vetos -v` e confirmar falha (RED)**
- [ ] **Step 3: Implementar helpers em `manifesto.py` e integração em `analisar_srt.py`**
- [ ] **Step 4: Rodar `.\venv\Scripts\python.exe -m unittest tests.test_portao_editorial_vetos tests.test_analisar_srt_seo tests.test_saneamento_manifesto tests.test_limpeza -v` e confirmar PASS (GREEN)**
- [ ] **Step 5: Commit (`feat(editorial): persistir vetos da etapa 4 em videos_vetados.json`)**

---

### Task 2: Portão Editorial Duplo em `curadoria_longos.py`

**Files:**
- Modify: `curadoria_longos.py`
- Test: `tests/test_curadoria_longos_otimizacao.py`

**Interfaces:**
- Consumes: `manifesto.carregar_videos_vetados`, `manifesto.registrar_video_vetado`, `manifesto.chave_video`, `manifesto.STATUS_DESCARTADO`.
- Produces em `curadoria_longos.py`: `NOTA_AFINIDADE_MINIMA`, `CATEGORIAS_EDITORIAIS_VALIDAS`, `video_descartado_no_manifesto`, `avaliar_afinidade_longo`, `curar_e_renderizar_longo(..., min_afinidade=...)`.

- [ ] **Step 1: Atualizar fixture e escrever novos testes de falha em `tests/test_curadoria_longos_otimizacao.py`**
- [ ] **Step 2: Rodar `.\venv\Scripts\python.exe -m unittest tests.test_curadoria_longos_otimizacao -v` e confirmar falha (RED)**
- [ ] **Step 3: Implementar filtragem de vetos e portão editorial *fail-closed* em `curadoria_longos.py`**
- [ ] **Step 4: Rodar `.\venv\Scripts\python.exe -m unittest tests.test_curadoria_longos_otimizacao tests.test_portao_editorial_vetos -v` e confirmar PASS (GREEN)**
- [ ] **Step 5: Commit (`feat(curadoria_longos): respeitar vetos da etapa 4 e impor portao editorial >= 85`)**

---

### Task 3: Blacklist Cultural Compartilhada e Fronteira de Palavra (`download.py` + `canais.json`)

**Files:**
- Modify: `download.py`
- Modify: `canais.json`
- Test: `tests/test_download_filtros.py`

**Interfaces:**
- Produces em `download.py`: `PALAVRAS_BLOQUEADAS_PADRAO`, `_termo_casa_titulo`, `combinar_palavras_bloqueadas`.

- [ ] **Step 1: Escrever os testes que falham em `tests/test_download_filtros.py`**
- [ ] **Step 2: Rodar `.\venv\Scripts\python.exe -m unittest tests.test_download_filtros -v` e confirmar falha (RED)**
- [ ] **Step 3: Implementar blacklist padrão com fronteira de início de palavra em `download.py` e atualizar `canais.json`**
- [ ] **Step 4: Rodar `.\venv\Scripts\python.exe -m unittest tests.test_download_filtros tests.test_manutencao_tecnica -v` e confirmar PASS (GREEN)**
- [ ] **Step 5: Commit (`feat(download): ampliar blacklist cultural e usar fronteira de palavra nos filtros`)**

---

### Task 4: Comando Reutilizável `--remover-video` em `publicar_youtube.py`

**Files:**
- Modify: `publicar_youtube.py`
- Test: `tests/test_remover_video_youtube.py`

**Interfaces:**
- Consumes: `manifesto.carregar`, `manifesto.atualizar_campos`, `manifesto.registrar_video_vetado`, `manifesto.chave_video`, `manifesto.agora_iso`, `manifesto.STATUS_DESCARTADO`.
- Produces em `publicar_youtube.py`: `remover_video_youtube(...)` e CLI `--remover-video` / `--motivo-remocao`.

- [ ] **Step 1: Escrever os testes que falham em `tests/test_remover_video_youtube.py`**
- [ ] **Step 2: Rodar `.\venv\Scripts\python.exe -m unittest tests.test_remover_video_youtube -v` e confirmar falha (RED)**
- [ ] **Step 3: Implementar `remover_video_youtube` e CLI em `publicar_youtube.py`**
- [ ] **Step 4: Rodar `.\venv\Scripts\python.exe -m unittest tests.test_remover_video_youtube tests.test_publicar_youtube_seo tests.test_alocador_slots_youtube -v` e confirmar PASS (GREEN)**
- [ ] **Step 5: Commit (`feat(publicar_youtube): adicionar --remover-video com saneamento de manifesto e veto`)**

---

### Task 5: Execução Real da Remoção de `QMGpshTYIfI` e Verificação Completa

- [ ] **Step 1: Rodar suíte completa `.\venv\Scripts\python.exe -m unittest discover -s tests -v`**
- [ ] **Step 2: Rodar dry-run `.\venv\Scripts\python.exe publicar_youtube.py --remover-video QMGpshTYIfI --simular --motivo-remocao "fuga_editorial_literatura_tv_senado"`**
- [ ] **Step 3: Executar remoção real `.\venv\Scripts\python.exe publicar_youtube.py --remover-video QMGpshTYIfI --motivo-remocao "fuga_editorial_literatura_tv_senado"`**
- [ ] **Step 4: Verificar `temp/tarefas_corte.json`, `temp/videos_vetados.json`, `publicar_youtube.py --agenda`, `curadoria_longos.py --simular` e re-executar toda a suíte `unittest`**
- [ ] **Step 5: Atualizar checklist do plano, commitar e informar `git push origin main` para o usuário**
