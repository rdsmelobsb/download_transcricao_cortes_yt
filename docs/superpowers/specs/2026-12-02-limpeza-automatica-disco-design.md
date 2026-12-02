# Design: Limpeza Automática de Disco nos Pipelines (YouTube & Kwai)

**Data:** 2026-12-02  
**Escopo:** Mudança pequena/focada (1 módulo novo + ajustes pontuais em 5 scripts existentes + testes `unittest`)

---

## 1. Intenção e Motivação

Os pipelines automatizados acumulam vídeos brutos em `temp/` e cortes renderizados em `cortes_prontos/` sem nunca removê-los. No estado atual do repositório há **27,87 GB** ocupados em disco (18,45 GB em `temp/` e 9,42 GB em `cortes_prontos/`), aproximando o limite do HD.

O objetivo é liberar espaço automaticamente ao final de cada execução dos pipelines — deletando vídeos originais após processamento completo e cortes após publicação nas plataformas aplicáveis — sem jamais apagar arquivos ainda necessários nem perder o histórico de métricas/agenda no manifesto.

---

## 2. Objetivos, Não-Objetivos e Anti-Objetivos

### Objetivos
- Deletar vídeos originais baixados em `temp/` ao final do `pipeline_youtube.py` somente quando já tiverem sido transcritos, analisados pela IA e tido todos os cortes pendentes renderizados com sucesso (após `curadoria_longos.py` também ter tido sua chance na execução).
- Deletar arquivos de mídia em `cortes_prontos/` (`.mp4` e `thumbnail_path` de longos) quando:
  - **Short (`tipo != "longo"`):** publicado no YouTube (`status == "publicado"`) **e** no Kwai (`publicado_kwai == True`).
  - **Short publicado apenas no YouTube há mais de 7 dias:** para evitar acúmulo eterno de cortes de score menor nunca escolhidos pelo Kwai.
  - **Vídeo longo (`tipo == "longo"`):** publicado no YouTube (`status == "publicado"`), já que longos nunca vão para o Kwai.
  - **Cortes encerrados sem publicação:** `status` em `("expirado_timing", "descartado_afinidade")`.
- Eliminar o vazamento de arquivos intermediários em `temp/` (`gancho_*`, `conteudo_*`, `cartela_intro_*`, `intro_*.mp3`, `yt_upload_*`, `norm_yt_*`, `concat_yt_*`) com `try/finally` na origem e varredura de órfãos na limpeza.
- Garantir que `gerador_srt.py` não falhe quando `temp/` ficar sem vídeos após a limpeza.
- Suportar modo `--simular` (dry-run) e execução avulsa para limpar o backlog atual (~25 GB).

### Não-Objetivos
- **Não remover entradas de `temp/tarefas_corte.json`:** o manifesto continua intacto para `avaliar_metricas.py`, `avaliar_metricas_kwai.py`, `agendador.py` e `reagendador_youtube.py`.
- **Não apagar `.srt` em `temp/`:** os arquivos de legenda são minúsculos (< 2 MB no total) e permanecem como registro leve de transcrição.
- **Não apagar** `historico_downloads.txt`, `historico_srt_analisados.txt`, relatórios `.md` nem os caches reutilizáveis das vinhetas (`temp/norm_abertura_16x9.mp4`, `temp/norm_encerramento_16x9.mp4`, `temp/norm_selo_9x16.mp4`).
- **Não alterar** a limpeza do armazenamento Android (já feita em `publicar_kwai.py`).

### Anti-Objetivos (falhas inaceitáveis)
- Apagar um vídeo original em `temp/` antes da análise do `.srt`, com corte ainda `pendente`, ou cujo corte `renderizado` não exista/esteja vazio em `cortes_prontos/`.
- Apagar um vídeo original antes de `curadoria_longos.py` executar naquela rodada.
- Apagar um Short publicado apenas em uma plataforma dentro da janela de 7 dias.
- Apagar arquivos temporários em uso por outra execução ativa do `pipeline_youtube.py`.
- Deletar qualquer arquivo ou alterar o manifesto quando `--simular` estiver ativo.

---

## 3. Restrições Técnicas
- **Ambiente Windows (NTFS):** falhas pontuais de remoção (`PermissionError`/`OSError`) devem registrar aviso no log e continuar sem abortar o pipeline.
- **Concorrência de manifesto:** toda gravação em `temp/tarefas_corte.json` feita pela limpeza deve usar `manifesto.atualizar_campos(...)` (protegido por `.manifesto.lock`).
- **Testes:** `unittest` da biblioteca padrão via `venv\Scripts\python.exe -m unittest`, sem novas dependências.
- **Workspace limpo:** preservar alterações locais não commitadas já existentes (`publicar_youtube.py`, `canais.json`, `prompts/`).

---

## 4. Abordagens Consideradas

| Abordagem | Resumo | Trade-offs | Decisão |
| :--- | :--- | :--- | :--- |
| **1. Módulo centralizado `limpeza.py` + higiene na origem** | Módulo único testável com `--simular`, chamado como etapa final de `pipeline_youtube.py` e `pipeline_kwai.py`, combinado com `try/finally` em `render_longo.py` e `publicar_youtube.py` e ajuste em `gerador_srt.py`. | Adiciona um módulo novo, mas centraliza toda a lógica destrutiva com segurança, auditabilidade e reaproveitamento na faxina retroativa. | **Escolhida** |
| **2. Deleção espalhada em cada script** | Cada script (`cortes.py`, `analisar_srt.py`, `publicar_youtube.py`, `publicar_kwai.py`) apaga seus arquivos imediatamente. | Quebra `curadoria_longos.py` se `cortes.py` deletar o original antes da etapa 5.5; duplica regras para vídeos vetados; dificulta dry-run e limpeza do estoque atual. | Descartada |
| **3. Tarefa separada no Agendador do Windows** | Script periódico diário fora dos pipelines. | Não limpa imediatamente ao fim de cada execução e adiciona mais uma tarefa agendada/sincronização de locks para manter. | Descartada |

---

## 5. Design da Solução (Abordagem 1)

### 5.1 Novo módulo `limpeza.py`
Concentra 3 rotinas independentes e componíveis, todas aceitando `simular: bool = False` e retornando contadores + bytes liberados:

1. **`limpar_videos_originais(...)`:**
   - Lista vídeos em `temp/` ignorando prefixos internos (`corte_`, `gancho_`, `conteudo_`, `cartela_intro_`, `norm_`, `yt_upload_`).
   - Um vídeo original `v.mp4` só é elegível se **todas** as condições abaixo forem verdadeiras:
     1. `v.with_suffix(".srt").name` consta em `historico_srt_analisados.txt`.
     2. Nenhuma tarefa no manifesto com `video_path == v.name` está com `status == "pendente"`.
     3. Toda tarefa com `video_path == v.name` e `status == "renderizado"` possui o arquivo `.mp4` correspondente existindo em disco com tamanho > 0 bytes.
   - Vídeos vetados pela curadoria IA (constam em `historico_srt_analisados.txt` e possuem 0 tarefas no manifesto) satisfazem as 3 condições e são removidos normalmente.
   - Mantém o `.srt` intacto.

2. **`limpar_cortes_prontos(..., max_dias_aguardando_kwai: int = 7)`:**
   - Percorre as tarefas do manifesto cujo arquivo (`arquivo_final` ou fallback `corte_<id>_*.mp4`) e/ou `thumbnail_path` ainda existam em `cortes_prontos/`.
   - Elegível para remoção de mídia quando:
     - `tipo == "longo"` e `status == "publicado"`; **ou**
     - `status in ("expirado_timing", "descartado_afinidade")`; **ou**
     - `tipo != "longo"` e `status == "publicado"` e `bool(publicado_kwai)` é `True`; **ou**
     - `tipo != "longo"` e `status == "publicado"` e não publicado no Kwai, porém com mais de `max_dias_aguardando_kwai` dias desde `publicado_em` (fallback: `criado_em`).
   - Ao remover (quando `not simular`), registra `arquivo_removido_em` (timestamp ISO) e `motivo_remocao` no manifesto via `manifesto.atualizar_campos(...)`.

3. **`limpar_temporarios_internos(..., ignorar_lock: bool = False)`:**
   - Se `not ignorar_lock` e `temp/.pipeline_youtube.lock` existir com idade < 3h, pula a remoção de temporários para evitar colisão com render/upload em andamento.
   - Remove sobras em `temp/` que batam com os padrões transitórios: `gancho_*.mp4`, `conteudo_*.mp4`, `cartela_intro_*.mp4`, `intro_*.mp3`, `frame_cartela_intro_*.png`, `lista_concat_longo.txt`, `yt_upload_*.mp4`, `norm_yt_*.mp4`, `concat_yt_*.txt`.
   - Preserva explicitamente caches de vinheta (`norm_abertura_16x9.mp4`, `norm_encerramento_16x9.mp4`, `norm_selo_9x16.mp4`).

4. **CLI (`python limpeza.py`):**
   - Flags: `--simular`, `--somente-originais`, `--somente-cortes`, `--somente-temporarios`, `--max-dias-kwai <N>` (padrão `7`), `--ignorar-lock`.
   - Exibe resumo claro por categoria (arquivos removidos/elegíveis e espaço em MB/GB liberado).

### 5.2 Higiene na origem (`render_longo.py` e `publicar_youtube.py`)
- **`render_longo.py`:** envolver a montagem em `renderizar_video_longo_com_metadados` em `try/finally` para apagar sempre os arquivos intermediários criados naquela execução (`gancho_*`, `intro_*.mp3`, `cartela_intro_*`, `conteudo_*`), e envolver `concatenar_videos` em `try/finally` para apagar `lista_concat_longo.txt`.
- **`publicar_youtube.py`:** envolver o upload em `fazer_upload_corte` em `try/finally` para garantir exclusão de `yt_upload_<id>.mp4` mesmo quando houver `HttpError`/cota excedida/erro de rede; envolver `_anexar_selo_youtube_short` em `try/finally` para garantir exclusão de `norm_yt_<id>.mp4` e `concat_yt_<id>.txt` mesmo se o `ffmpeg` falhar.

### 5.3 Resiliência a `temp/` sem vídeos (`gerador_srt.py`)
- Em `encontrar_videos_pendentes`:
  - Ignorar arquivos temporários/cache (`corte_`, `gancho_`, `conteudo_`, `cartela_intro_`, `norm_`, `yt_upload_`) para que o Whisper nunca tente transcrever arquivos internos.
  - Quando não houver nenhum vídeo pendente (inclusive quando `temp/` estiver vazio de `.mp4`), retornar `[]` em vez de lançar `FileNotFoundError`, encerrando `gerador_srt.py` com código `0`.

### 5.4 Integração nos Pipelines
- **`pipeline_youtube.py`:** adicionar etapa final `7/7 Limpeza de Disco` rodando `[py, "limpeza.py", "--ignorar-lock"]` (adicionando `--simular` quando `args.simular` estiver ativo).
- **`pipeline_kwai.py`:** adicionar etapa final `3/3 Limpeza de Cortes Publicados` rodando `[py, "limpeza.py", "--somente-cortes"]`.

---

## 6. O Que Fica para o Plano de Implementação
- Assinaturas exatas das funções em `limpeza.py` e mapeamento de tarefas TDD.
- Cobertura de testes `unittest` em `tests/test_limpeza.py` (incluindo todos os cenários de proteção, TTL de 7 dias, longos + thumbnails, falha de FFmpeg, dry-run, `gerador_srt.py` vazio, e `try/finally` em `render_longo.py` / `publicar_youtube.py`).
- Validação final no workspace real rodando `python limpeza.py --simular` antes de executar a limpeza retroativa.
