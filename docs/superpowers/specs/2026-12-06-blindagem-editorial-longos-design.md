# Design: Blindagem Editorial (Etapa 4 → 5.5), Blacklist Cultural e Remoção de `QMGpshTYIfI`

**Data:** 2026-12-06  
**Escopo:** Mudança focada em 5 módulos existentes (`manifesto.py`, `analisar_srt.py`, `curadoria_longos.py`, `download.py`, `publicar_youtube.py`), configuração (`canais.json`) e testes `unittest`.

---

## 1. Intenção e Motivação

Na execução de 06/12/2026 (08:00), o vídeo `SLPsUhsl1JM` (*"Regina Dalcastagnè fala do seu livro 'Uma História da Literatura Brasileira Contemporânea'"*, TV Senado) passou pelos filtros de `download.py`, consumiu 10m52s em transcrição CPU, foi corretamente **vetado** pelo portão editorial na Etapa 4 (`analisar_srt.py`), mas acabou sendo capturado pela Etapa 5.5 (`curadoria_longos.py`) porque:

1. `analisar_srt.py` não persiste um registro explícito quando veta um vídeo inteiro (`[]`) ou quando todos os cortes caem abaixo de `NOTA_AFINIDADE_MINIMA` (85).
2. `curadoria_longos.py` filtra apenas vídeos que já têm `tipo == "longo"` no manifesto, ignorando vetos e cortes descartados da Etapa 4.
3. `curadoria_longos.py` não solicita nem valida `nota_afinidade` / `categoria_editorial` no Gemini e grava `nota_afinidade: 95` e `categoria_editorial: "POLITICA_BRASILIA"` fixos.
4. `canais.json` não bloqueava termos literários/culturais recorrentes (`livro`, `literatura`, `poesia`, `romance`, `concerto`) em `SENADO FEDERAL`, `CAMARA DOS DEPUTADOS` e `GOV.BR`.

Como consequência, o vídeo literário gerou `longo_SLPsUhsl1JM_auto.mp4` (13m11s adicionais) e foi agendado no YouTube (`QMGpshTYIfI`) para 09/12/2026 às 11:30.

---

## 2. Objetivos, Não-Objetivos e Anti-Objetivos

### Objetivos
- Apagar `QMGpshTYIfI` via YouTube Data API (`youtube.force-ssl`) e sanear `longo_SLPsUhsl1JM_1` no manifesto, liberando o slot de **09/12/2026 às 11:30**.
- Persistir vetos editoriais da Etapa 4 em `temp/videos_vetados.json` e fazê-los bloquear automaticamente a Etapa 5.5 (`curadoria_longos.py`).
- Exigir avaliação editorial própria (`nota_afinidade >= 85`, `categoria_editorial != "FORA_DO_NICHO"`, `vetado != True`, comportamento *fail-closed*) também em `curadoria_longos.py`, registrando nota, categoria e justificativa reais no manifesto.
- Ampliar a blacklist cultural em `canais.json` e centralizar `PALAVRAS_BLOQUEADAS_PADRAO` em `download.py`, usando correspondência com fronteira de início de palavra (`(?<!\w)`) para evitar falsos positivos de substring.

### Não-Objetivos
- Migração ou aceleração com `faster-whisper` (incompatível no `venv` atual em Python 3.15.1 por ausência de wheels Windows para `onnxruntime` e `av`).
- Trava rígida de duração máxima de Shorts (ex.: caso `SsQc0MT2Q08_2` com 107s).
- Alterações no pipeline Kwai ou no `reagendador_youtube.py`.

### Anti-Objetivos (falhas inaceitáveis)
- Gravar registros sintéticos de veto dentro de `temp/tarefas_corte.json` (9 scripts leem esse arquivo assumindo itens de corte reais; `cortes.py --todos` tenta renderizar qualquer item com `status != "publicado"`).
- Bloquear títulos políticos válidos por colisão de substring parcial (ex.: `"arte"` casando `"parte"` ou `"carteira"`).
- Aprovar vídeo longo quando o modelo omitir `nota_afinidade` ou retornar categoria desconhecida (*fail-open*).
- Remover `temp/videos_vetados.json` durante a limpeza automática de disco (`limpeza.py`).
- Executar `git push` automaticamente (o usuário executa push manualmente no CMD).

---

## 3. Restrições Técnicas

- **Compatibilidade Python:** manter 100% compatibilidade com o `venv` local (Python 3.15.1), sem adicionar novas dependências ao `requirements.txt`.
- **Preservação de contratos existentes:** manter as mensagens de log verificadas em `tests/test_curadoria_longos_otimizacao.py` (`"nenhum vídeo original elegível"`, `"inferior ao mínimo de 10 min"`, `"curadoria de longos concluída"`, `"google.genai"`).
- **Atomicidade e isolamento:** `temp/videos_vetados.json` deve usar gravação atômica (`.json.tmp` + `os.replace`) e resolução dinâmica do caminho para suportar `patch.object` em testes.
- **TDD & Verificação:** desenvolvimento dirigido por testes (`unittest`) e verificação completa antes de declarar conclusão.

---

## 4. Abordagens Consideradas

| Abordagem | Resumo | Trade-offs | Decisão |
| :--- | :--- | :--- | :--- |
| **1. Registro dedicado de vetos + Portão duplo + Blacklist base** | `temp/videos_vetados.json` via `manifesto.py`; `analisar_srt.py` grava/remove vetos; `curadoria_longos.py` respeita vetos + impõe `>= 85/100`; `download.py` aplica blacklist base com fronteira de palavra + reforço em `canais.json`; `publicar_youtube.py --remover-video` reutilizável. | Introduz um arquivo auxiliar leve (`temp/videos_vetados.json`), mas não arrisca regressões em `tarefas_corte.json`, mantém `curadoria_longos.py` autônomo e evita falsos positivos. | **Escolhida** |
| **2. Whitelist estrita pela Etapa 4 ("só vira longo se teve Short aprovado")** | Sem arquivo de vetos; `curadoria_longos.py` exige Short aprovado no manifesto; remoção pontual via script avulso; edição apenas em `canais.json`. | Zero arquivo novo, porém impede gerar vídeo longo de um discurso sem Short aprovado e exige duplicar termos em cada canal novo. | Descartada |
| **3. Gravar vetos em `temp/tarefas_corte.json`** | Inserir entradas falsas `descartado_afinidade` para vídeos vetados. | Risco alto de quebra nos 9 consumidores do manifesto (como `cortes.py --todos`). | Descartada |

---

## 5. Desenho por Módulo

### 5.1 `manifesto.py`
- Constante `VIDEOS_VETADOS_FILE = TEMP_DIR / "videos_vetados.json"`.
- Helpers: `carregar_videos_vetados`, `salvar_videos_vetados`, `registrar_video_vetado`, `remover_video_vetado`, `video_esta_vetado`, indexados pela chave estável `chave_video(video_path)` (idêntica para `.mp4` e `.srt`).

### 5.2 `analisar_srt.py`
- Função `atualizar_veto_editorial_video(video_path, cortes_gerados, min_afinidade)`:
  - Registra o vídeo em `temp/videos_vetados.json` quando o Gemini retorna `[]` **ou** quando todos os cortes retornados ficam `descartado_afinidade`.
  - Remove eventual veto anterior caso uma reanálise aprove ao menos 1 corte (`pendente`).
- `main()` invoca essa sincronização em ambos os caminhos e contabiliza vídeos integralmente vetados.

### 5.3 `curadoria_longos.py`
- Adiciona `NOTA_AFINIDADE_MINIMA = 85`, `CATEGORIAS_EDITORIAIS_VALIDAS`, `--min-afinidade`, `video_descartado_no_manifesto(...)` e `avaliar_afinidade_longo(...)`.
- Antes de chamar `ffprobe`/Gemini, pula qualquer candidato cujo `chave_video` esteja em `videos_vetados.json` **ou** cujos cortes da Etapa 4 no manifesto estejam 100% em `descartado_afinidade`.
- Inclui o Portão de Afinidade Editorial no prompt do Gemini exigindo `vetado`, `nota_afinidade`, `categoria_editorial` e `justificativa_afinidade`.
- Avalia de forma *fail-closed* antes de renderizar; se reprovado, registra veto em `videos_vetados.json` (quando não `--simular`) e não renderiza.
- Se aprovado, grava `nota_afinidade`, `categoria_editorial` e `justificativa_afinidade` reais no manifesto.

### 5.4 `download.py` e `canais.json`
- Define `PALAVRAS_BLOQUEADAS_PADRAO` em `download.py` (`livro`, `literatura`, `poesia`, `romance`, `exposicao`, `concerto`, `cinema`, `teatro`, `musica`, `orquestra`, `coral`) e `combinar_palavras_bloqueadas(canal)` (com opt-out `"usar_bloqueios_padrao": false`).
- Atualiza `criar_filtro_video` para usar fronteira no início da palavra `(?<!\w)<termo>` via `_termo_casa_titulo`.
- Amplia explicitamente `palavras_bloqueadas` em `canais.json` para `TV BRASIL`, `GOV.BR`, `CAMARA DOS DEPUTADOS` e `SENADO FEDERAL`.

### 5.5 `publicar_youtube.py`
- Adiciona `remover_video_youtube(...)` e flags CLI `--remover-video <youtube_id>` e `--motivo-remocao` (respeitando `--simular`):
  - Chama `youtube.videos().delete(id=...)` (tratando HTTP 404/`videoNotFound` sem abortar; relançando outros erros HTTP antes de mexer no manifesto).
  - Atualiza itens correspondentes no manifesto via `manifesto.atualizar_campos` (`status = "descartado_afinidade"`, limpa `agendado_para_brt`, `agendado_para_utc`, `youtube_video_id`, `youtube_url`, registra `youtube_video_id_removido`, `removido_youtube_em`, `motivo_remocao_youtube`).
  - Registra o vídeo de origem em `temp/videos_vetados.json`.

---

## 6. O que Fica a Cargo da Implementação
- Redação exata das mensagens de log nos novos desvios.
- Estrutura detalhada dos novos módulos de teste `unittest` em `tests/`.
- Commits locais granulares após cada ciclo TDD aprovado (sem `git push`).
