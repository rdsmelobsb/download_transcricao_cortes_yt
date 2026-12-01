---
name: pipeline-cortes-youtube-kwai
description: Orquestra o pipeline completo de produção e postagem de cortes (YouTube Shorts e Kwai) cobrindo monitoramento (download.py), transcrição (gerador_srt.py), curadoria IA (analisar_srt.py), renderização (cortes.py), publicação no YouTube (publicar_youtube.py) e publicação no Kwai via Android ADB (publicar_kwai.py). Use sempre que o usuário pedir para monitorar canais, transcrever, analisar, renderizar ou publicar cortes.
---

# Pipeline Automatizado de Cortes (YouTube Shorts & Kwai)

Esta skill define a arquitetura, os contratos de dados e as regras operacionais do projeto `download_transcricao_cortes_yt`. **Não altere nomes de pastas, assinaturas de funções ou filtros FFmpeg já estabelecidos sem autorização explícita do usuário.**

## 1. Estrutura de Diretórios e Arquivos

* `temp/`: Diretório central de entrada e trabalho. Armazena vídeos baixados (`<YYYYMMDD>_<video_id>_<titulo>.mp4` ou `<job_id>_raw.mp4`) e suas transcrições correspondentes (`.srt`).
* `temp/tarefas_corte.json`: **Manifesto acumulativo e fonte única de verdade** dos cortes. Gerado pelo `analisar_srt.py`, atualizado pelo `cortes.py` e finalizado pelo `publicar_youtube.py` / `publicar_kwai.py`. Cada item tem `id` estável (`<video_id>_<n>`), `ordem`, `horario_sugerido`, `nome`, `video_path`, `title`, `start`, `end`, `titulo_capa`, `texto_publicacao`, `hashtags`, `status` (`pendente` → `renderizado` → `publicado`), `criado_em`, `arquivo_final`, `modo`, `youtube_video_id`, `youtube_url`, `publicado_kwai` e `kwai_publicado_em`.
* `manifesto.py`: Centralizador de leitura e escrita atômica do manifesto usando lockfile (`temp/.manifesto.lock`). Use sempre `manifesto.atualizar_campos()` ou `manifesto.atualizar_tarefa()` para evitar concorrência e sobrescrita de dados entre o publicador do YouTube e do Kwai.
* `ponderador_fila.py`: Motor de scoring térmico dinâmico e multicritério (Afinidade 35% + Temperatura 25% + Frescor 25% + Packaging 15%). Detecta breaking news, transmissões ao vivo e figuras de alto apelo político (Lula, Janones, Bolsonaro, STF, Haddad) para repriorizar e furar filas de cortes estocados.
* `reagendador_youtube.py`: Reagendador inteligente do YouTube via Data API v3 (`videos.update(status.publishAt)`). Permite que cortes quentes empurrem cortes frios já agendados para datas futuras gastando apenas 50 unidades de cota por swap.
* `render_longo.py` + `gerar_thumbnail_longo.py`: Montagem de vídeos longos 16:9 (`1920x1080`, `30 fps`, `48000 Hz` estéreo) com gancho inicial, cartela Pillow + narração neural (`edge-tts pt-BR-AntonioNeural`), vinhetas e geração automática de thumbnail (`1280x720`).
* `assets/vinheta/`: Vinhetas oficiais do canal (`abertura_16x9.mp4`, `encerramento_16x9.mp4` para longos e `selo_9x16.mp4` para Shorts no YouTube).
* `publicar_youtube.py` + `agendador.py`: Upload e agendamento sem colisões no YouTube via API v3 (OAuth2), com espaçamento mínimo de 120 min, rotação temática diária, transbordo automático, upload de thumbnail (`thumbnails.set`) e anexo de `selo_9x16.mp4` apenas nos Shorts do YouTube.
* `publicar_kwai.py`: Publicação no app Android do Kwai (`com.kwai.video`) via ADB + `uiautomator2` (auto-conecta em celular USB ou BlueStacks `127.0.0.1:6610`), canal **Mathilda News** (`#MathildaNews` e `/sdcard/Movies/MathildaNews/`), com Score Kwai térmico, envio determinístico via `ACTION_SEND`, espera dinâmica de processamento e flag `--sim`.
* `avaliar_metricas.py` + `avaliar_metricas_kwai.py`: Auditoria de métricas reais do YouTube (`yt-dlp` paralelo) e do Kwai (ADB), gerando dashboards (`relatorio_desempenho_yt.md` e `relatorio_desempenho_kwai.md`) e retroalimentando `analisar_srt.py` via `prompts/padroes_vencedores.json` e `prompts/padroes_vencedores_kwai.json`.
* `validador_packaging.py`: Linter PT-BR de CTR (`yt-package`) acoplado ao `analisar_srt.py` (Shorts) e ao `curadoria_longos.py` (Longos 16:9) que garante complementaridade entre `title` e capa/thumbnail.
* `otimizador_youtube_ptbr.py`: Validador PT-BR de `yt-seo` (2 linhas de topo + queries + até 15 tags / 480 chars), `yt-chapters` (00:00, >= 3 capítulos, >= 10s com offset real via `ffprobe`) e `yt-script` (score de hooks para narração neural), com CTA Telegram exclusivo em vídeos longos 16:9.
* `pesquisar_virais.py`: Radar semanal de outliers políticos BR usando `.agent/skills/yt-viral/swipe.py` (salva `cortes_prontos/outliers_politica_br.md`).
* `pipeline_youtube.py`, `pipeline_kwai.py` e `agendar_pipelines_windows.ps1`: Orquestradores diários com lockfile e logs em `logs/`, agendados no Windows Task Scheduler (**08:00/17:00 YouTube** e **09:00/18:00 Kwai**).
* `client_secrets.json` e `token.json`: Credenciais OAuth da Google API (protegidas no `.gitignore`).
* `prompts/politica_direta.md`: Prompt editorial lido pelo `analisar_srt.py` (placeholders `{{VIDEO_FILENAME}}`, `{{MAX_CORTES}}`, `{{TRANSCRICAO_SRT}}`). Ajustes de curadoria devem ser feitos neste arquivo, nunca no código.
* `cortes_prontos/`: Diretório de saída dos cortes renderizados (`corte_<id>_<sufixo_formato>_<nome_limpo>.mp4`).
* `cortes_prontos/kit_publicacao.md`: Documento Markdown regenerado pelo `analisar_srt.py` com o Kit de Publicação de todos os cortes ainda não `publicado` (título de capa, texto em 4 partes e 5 hashtags iniciadas por `#PolíticaDireta`).
* `canais.json`: Lista de canais monitorados (`nome`, `url`, `ativo`, `max_recentes`, `duracao_min_segundos`, `duracao_max_segundos`).
* `historico_downloads.txt`: Arquivo de controle do `yt-dlp` (`download_archive`) para evitar downloads duplicados.
* `historico_srt_analisados.txt`: Arquivo de controle dos `.srt` já processados pelo `analisar_srt.py`.
* `cookies.txt`: Autenticação opcional na raiz do projeto.
* `.env`: Contém a chave `GEMINI_API_KEY` do Google AI Studio utilizada pelo `analisar_srt.py`.

## 2. Etapas do Fluxo Operacional

### Etapa 1: Coleta e Monitoramento (`download.py`)

* **Modo Monitoramento:** Executar `python download.py --monitor` (ou `--dry-run` para simulação). Lê `canais.json`, ignora transmissões ao vivo (`is_live`) e aplica os filtros de duração mínima/máxima.
* **Modo Manual:** Executar `python download.py` e fornecer a URL quando solicitado.
* **Requisito Técnico do `yt-dlp` (Node.js + EJS + `youtubetab`):** Ao utilizar `cookies.txt`, a função `_opcoes_base_ydl()` deve sempre manter `"js_runtimes": {"deno": {"path": None}, "node": {"path": None}}`, `"remote_components": ["ejs:github"]` e `"extractor_args": {"youtubetab": {"skip": ["authcheck"]}}`.
* **Troubleshooting de URLs de Canais (`[youtube:tab]` 404 / `Failed to resolve url`):** Alguns handles com caracteres especiais ou sufixos gerados pelo YouTube (ex.: `@MidiaNINJA-p1k/videos`) retornam HTTP 404 na extração de aba. Sempre que isso ocorrer, descubra o `channel_id` oficial com `.\venv\Scripts\yt-dlp.exe --print "%(channel_id)s" "ytsearch1:<Nome do Canal>"` e atualize a URL no `canais.json` para o formato canônico `https://www.youtube.com/channel/<CHANNEL_ID>/videos`.

### Etapa 2: Transcrição (`gerador_srt.py`)

* Executar `python gerador_srt.py [modelo]` (padrão: `base`; opções: `tiny`, `base`, `small`, `medium`, `large`, `large-v1`, `large-v2`, `large-v3`, `turbo`).
* O script varre automaticamente `temp/` (e a raiz) buscando vídeos sem `.srt` correspondente, ignorando arquivos iniciados por `corte_`.
* Idioma fixo: `pt` (`fp16=False`).

### Etapa 3: Análise do `.srt` e Geração de Tarefas (`analisar_srt.py` ou Agente Analista)

* **Modo Automatizado via Gemini API (`analisar_srt.py`):**
  * Requer `GEMINI_API_KEY` configurada no arquivo `.env`.
  * **Interativo:** `python analisar_srt.py` (lista os `.srt` de `temp/` identificando `[NOVO]` vs `[JÁ ANALISADO]`).
  * **Automático em lote:** `python analisar_srt.py --novos` (processa todos os `.srt` pendentes sem interação).
  * **Arquivo específico:** `python analisar_srt.py <nome_ou_id_do_video>` (opções adicionais: `--max-cortes 3`, `--modelo gemini-2.5-flash`).
  * **Invariante de Precisão:** O prompt editorial vem de `prompts/politica_direta.md` (3 cortes entre 45s e 100s distribuídos por perfil nos horários `11:30`, `17:30` e `20:30`; ver skill [politica-direta-cortes](../politica-direta-cortes/SKILL.md)). O script pré-processa o `.srt` anotando cada linha de timestamp com os segundos exatos em float (`[inicio_s --> fim_s]`), sanitiza o campo `"nome"`, **atualiza o manifesto `temp/tarefas_corte.json` (sem tocar em `cortes.py`)** e regenera o Kit de Publicação em `cortes_prontos/kit_publicacao.md`.
  * **Reanálise de um vídeo:** substitui apenas os cortes daquele vídeo (cortes `publicado` são preservados; cortes já `renderizado` substituídos geram aviso). Cortes de outros vídeos nunca são alterados.

Ao analisar um arquivo `.srt` (via script ou diretamente pelo agente, seguindo a skill [politica-direta-cortes](../politica-direta-cortes/SKILL.md)):

1. **Seleção de Trechos (Padrão Política Direta):** Selecionar exatamente **3 cortes principais** por arquivo (duração alvo entre **45s e 100s**), com gancho forte nos primeiros 3 segundos, fechamento conclusivo e correção de distorções do STT nos títulos/textos. Priorizar impacto no bolso do trabalhador, direitos sociais, soberania nacional, economia real, democracia e combate à desinformação.
2. **Distribuição na Grade Diária:**
   * **Ordem 1 (`"11:30"`):** Utilidade pública, economia, medidas práticas ou impacto direto no cotidiano.
   * **Ordem 2 (`"17:30"`):** Debate quente, análise política, cobrança ou contraponto estratégico.
   * **Ordem 3 (`"20:30"`):** Maior carga emocional, posicionamento firme, valorização institucional ou alto compartilhamento orgânico.
3. **Kit de Publicação Obrigatório:** Para cada corte, entregar título de capa com selo em caixa alta (`"RECADO DIRETO: '...'"`, `"UTILIDADE PÚBLICA: '...'"`), texto de publicação em 4 partes (contextualização, citação limpa, fecho analítico e CTA para comentários no YouTube e grupos no Kwai) e exatamente 5 hashtags iniciadas por `#PolíticaDireta` (salvo em `cortes_prontos/kit_publicacao.md`).
4. **Contrato do Manifesto (`temp/tarefas_corte.json`):** Nunca editar código Python para registrar cortes. Cada item segue o esquema abaixo (ids estáveis `<video_id>_<n>`; `status`: `pendente` → `renderizado` → `publicado`):

```json
{
  "id": "JHIJDjlMYNQ_1",
  "ordem": 1,
  "horario_sugerido": "11:30",
  "nome": "Nome Curto Sem Acentos Ou Caracteres Especiais",
  "video_path": "nome_exato_do_arquivo_em_temp.mp4",
  "title": "Título magnético com gancho para publicação",
  "start": 251.120,
  "end": 312.240,
  "titulo_capa": "...", "texto_publicacao": "...", "hashtags": "#PolíticaDireta ...",
  "status": "pendente", "criado_em": "...", "arquivo_final": null, "modo": null
}
```

*Nota:* O campo `video_path` deve conter o nome do arquivo dentro de `temp/` (a função `localizar_video()` resolve automaticamente em `temp/`).

### Etapa 4: Escolha do Modo de Corte e Renderização (`cortes.py`)

* O `cortes.py` lê `temp/tarefas_corte.json` e renderiza por padrão **apenas os cortes `pendente`**, marcando-os como `renderizado` (com `arquivo_final` e `modo`) ao concluir cada um.
* **Interativo:** `python cortes.py` (pergunta o modo 1 a 5).
* **Automático (agendável):** `python cortes.py --modo 5`.
* **Corte específico:** `python cortes.py --modo 5 --id JHIJDjlMYNQ_1` (repetível). **Re-renderizar tudo não publicado:** `--todos`.

Selecionar o modo adequado ao vídeo:

* **Modo `1` (`vertical_intermed`):** Vertical 9:16 (1080x1920) com respiro/barras (`fator_largura = 1.05`). Ideal para entrevistas/coletivas onde cortar as laterais perderia contexto.
* **Modo `2` (`original`):** Mantém proporção original, apenas recorta início e fim.
* **Modo `3` (`com_blur`):** Aplica escala 1080x1920 com `delogo` no centro (`x=280:y=520:w=520:h=60`) e rodapé (`x=300:y=1750:w=480:h=70`).
* **Modo `4` (`vertical_com_blur`):** Combina Modo `1` + filtros `delogo` do Modo `3`. Ideal para vídeos reaproveitados com marcas d'água centrais/inferiores.
* **Modo `5` (`vertical_tela_cheia`):** Crop 9:16 puro em tela cheia (1080x1920) sem barras pretas. Ideal para falas solo centralizadas.

### Etapa 5: Publicação, Agendamento e Reorganização no YouTube (`publicar_youtube.py` + `agendador.py` + `reagendador_youtube.py`)

* **Autenticação:** Lê `client_secrets.json` na primeira execução e salva a sessão em `token.json`.
* **Agendador Anti-Canibalização (`agendador.py`):** Lê todos os slots já ocupados (`agendado_para_brt` / `agendado_para_utc`) no manifesto, garante espaçamento mínimo de **120 minutos (2h)** entre quaisquer dois Shorts, intercala vídeos de origens diferentes (Round-Robin / rotação por faixa) para não repetir tema no mesmo dia e faz transbordo automático do estoque para os dias seguintes.
* **Reorganização Dinâmica de Fila (`reagendador_youtube.py`):** Antes de agendar novos vídeos, compara os cortes recém-renderizados com os agendados futuros no YouTube. Se um corte quente (score térmico $\ge 85$, breaking/live) superar um corte agendado por mais de 12 pontos, realiza o remanejamento automático de slots via `videos.update(status.publishAt)`, antecipando a pauta urgente para hoje/amanhã nos horários nobres (11:30, 17:30 ou 20:30).
* **Comandos:**
  * `python publicar_youtube.py --simular` (exibe a reorganização proposta e o calendário completo antes de subir)
  * `python publicar_youtube.py --agenda` (mostra os cortes futuros já programados)
  * `python publicar_youtube.py --todos --por-dia 6 --limite 3` (reorganiza se necessário e sobe os próximos 3 cortes sem colisões)
  * `python publicar_youtube.py --sem-reorganizar` (desativa a verificação e troca de slots futuros)
* **Opções adicionais:** `--privado`, `--imediato`, `--amanha`, `--intervalo-min N`, `--sem-intercalar`.
* **Atualização de Estado:** Após cada upload, grava `status: "publicado"`, `youtube_video_id`, `youtube_url`, `agendado_para_brt` e `agendado_para_utc` atomicamente no manifesto. Se atingir `quotaExceeded`, encerra graciosamente preservando os demais cortes como `renderizado` para o dia seguinte.
* **Cota da API do YouTube:** Cada upload consome 1.600 unidades da cota diária (10.000 unidades). Um reagendamento via `videos.update` consome apenas 50 unidades. Limite máximo gratuito: **6 uploads por dia**.

### Etapa 6: Publicação Automatizada no Kwai via Android (`publicar_kwai.py`)

* **Por que Android ADB e não Web:** O Kwai não oferece portal web aberto de upload (`kwai.com/creator` retorna 404). O script usa `uiautomator2` + `adbutils` (que já inclui `adb.exe` embutido no `venv`).
* **Sincronização YouTube → Kwai (`pipeline_kwai.py`):** Aguarda automaticamente `temp/.pipeline_youtube.lock` liberar (`_aguardar_pipeline_youtube()`) antes de iniciar o Kwai, garantindo execução sequencial.
* **Filtro de Longos:** `publicar_kwai.py` ignora automaticamente tarefas com `tipo == "longo"` e não aplica vinhetas.
* **Canal e Identidade:** Canal **Mathilda News** (`#MathildaNews`). Destino temporário no aparelho: `/sdcard/Movies/MathildaNews/`.
* **Seleção Inteligente (Score Kwai Térmico):** Pontua cortes pendentes (`publicado_kwai != true`) priorizando duração entre 45s e 75s, gatilhos de capa, **temperatura de pauta (lives/Lula/Janones)**, **frescor temporal** e diversidade temática. Cortes quentes furam a fila do `--top N` automaticamente.
* **Fluxo Determinístico (`ACTION_SEND` + MediaStore):**
  1. Envia o `.mp4` via `adb push` para `/sdcard/Movies/MathildaNews/` e consulta o MediaStore (`content://media/external/video/media/<_id>`). **Nunca selecionar vídeos pela galeria do Kwai**, pois o app salva cópias exportadas com timestamp mais recente causando duplicatas.
  2. Dispara `am start -a android.intent.action.SEND -t video/mp4 --eu android.intent.extra.STREAM <content_uri> -n com.kwai.video/com.kscorp.oversea.platform.router.ui.UriRouterActivity -f 0x1`.
  3. **Resource-IDs nativos calibrados (`com.kwai.video`):** `v_cut_next` (Próximo no corte) → `music_close_view` (remove música automática) → `edit_next_button` (Próximo na edição) → `editor` (cola legenda via `set_clipboard` + `input keyevent 279` / `KEYCODE_PASTE` para manter acentos PT-BR, depois `back`) → `post` (clique no botão laranja inferior na metade inferior da tela).
  4. Atualiza `publicado_kwai: true` e `kwai_publicado_em` atomicamente no manifesto e remove o `.mp4` temporário de `/sdcard/Movies/MathildaNews/`.
* **Comandos:**
  * `python publicar_kwai.py --top 1 --preparar` (envia e cola legenda, pausando antes de publicar)
  * `python publicar_kwai.py --top 3 --sim` (publicação automática em lote com confirmação de envio e intervalo anti-bot)
  * `python publicar_kwai.py --ids <id1> <id2>` (publica cortes específicos informados)
  * `python publicar_kwai.py --inspecionar` (lista textos e resource-ids da tela atual do celular)

### Etapa 7: Auditoria de Métricas e Retroalimentação IA (`avaliar_metricas.py`)

* **Coleta de Métricas em Paralelo:** Executar `python avaliar_metricas.py` (ou com `--workers 8`). Consulta o YouTube via `yt-dlp` em multi-thread sem gastar cota da API, capturando `views`, `likes`, `comments` e diferenciando vídeos já públicos de vídeos agendados (`Private`).
* **Ciclo de Retroalimentação (Feedback Loop):**
  1. Atualiza o manifesto `temp/tarefas_corte.json` com o bloco `metricas_yt` de cada corte publicado.
  2. Clusteriza os dados identificando: faixa de duração vencedora (ex: `90s a 100s`), selos de capa com maior conversão e horários de pico.
  3. Gera o dashboard executivo em Markdown em `cortes_prontos/relatorio_desempenho_yt.md`.
  4. Exporta a diretriz de audiência para `prompts/padroes_vencedores.json`.
  5. O `analisar_srt.py` consome automaticamente essa diretriz e injeta no prompt do Gemini, fazendo a IA priorizar trechos e ganchos semelhantes aos campeões de visualizações do canal.

## 3. Regras de Segurança e Governança

* **Invariante FFmpeg (`concat`) e Cartelas:** Antes de usar `ffmpeg -f concat`, normalizar todos os blocos para o mesmo padrão (`30 fps`, `48000 Hz`, `2 canais` estéreo e mesma resolução) para não corromper áudio nem esticar duração. No Windows, gerar cartelas com **Pillow (`PIL`)** + `ffmpeg -loop 1` em vez de `drawtext` com caminhos de fonte.
* Nunca apagar arquivos da pasta `temp/` nem limpar `historico_downloads.txt` ou `historico_srt_analisados.txt` sem solicitação explícita.
* **Scripts em execução:** se o usuário avisar que está executando um script, limitar-se a leitura e diagnóstico; não editar arquivos nem rodar comandos que interfiram até ele liberar.
* **Fontes de conteúdo:** ao adicionar ou ativar canais em `canais.json`, lembrar o usuário de confirmar que tem licença/autorização para reutilizar o conteúdo (direitos autorais e política de conteúdo reutilizado do YouTube).
* **Git:** o agente pode preparar `git add`/`git commit`, mas **nunca deve executar `git push`** (o Git Credential Manager aguarda login interativo e trava em background); entregar o comando `git push origin main` para o usuário rodar no próprio terminal. Ao criar `requirements.txt`, acrescentar `!requirements.txt` ao `.gitignore` (a regra `*.txt` o ignoraria).
* **Execução fora do sandbox:** comandos que gravam em `.git` (`git add`, `git commit`), acesso à rede (`yt-dlp`, Gemini API, YouTube API) e comunicação ADB (`127.0.0.1:5037` / USB) precisam de `BypassSandbox`.
* **Segurança de Credenciais:** `client_secrets.json` e `token.json` nunca devem ser versionados no Git (sempre protegidos no `.gitignore`).
* **Idioma e Plataformas:** Escrever todos os títulos e textos estritamente em Português do Brasil (PT-BR) e direcionar entregas exclusivamente para **YouTube Shorts** e **Kwai** (nunca mencionar ou formatar para TikTok).
* Sempre validar se o `video_path` de cada item do manifesto `temp/tarefas_corte.json` corresponde a um arquivo existente em `temp/` antes de executar `cortes.py`. Nunca editar `cortes.py` para registrar cortes.
* Ao finalizar um lote de cortes, apresentar um resumo claro listando: vídeo de origem, modo FFmpeg aplicado, horários sugeridos e caminhos dos arquivos gerados em `cortes_prontos/`.

## 4. Contexto Estratégico e Ambiente Ativo

* **Funil de Monetização:** A audiência gerada pelo canal **Política Direta** no Kwai (`rdsdogsLover`, ~13,9 mil seguidores, média ~727 views/vídeo) direciona tráfego para o canal de ofertas/afiliados no Telegram **`t.me/promosgeektech`**, operado pelo projeto irmão `bot_afiliados_magalu` (`C:\Users\RafaelMelo-MGInfo\Desktop\Nova pasta\bot_afiliados_magalu`).
* **Duração Vencedora Validada (YouTube + Kwai):** **60s a 75s** apresentou o melhor desempenho em ambas as plataformas.
* **Dispositivos Android ADB:** Celular físico Samsung S25 (`RQGL405VTMR` via USB) ou emulador **BlueStacks 5** (`127.0.0.1:6610`, detectado automaticamente).
* **Agendamento Diário Ativo no Windows:** `PoliticaDireta_Pipeline_YouTube` (**08:00 e 17:00**, máx. 3 uploads/execução = 6/dia) e `PoliticaDireta_Pipeline_Kwai` (**09:00 e 18:00**, TOP 3 + métricas). Logs em `logs/`.
