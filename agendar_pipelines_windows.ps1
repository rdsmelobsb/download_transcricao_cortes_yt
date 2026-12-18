<#
.SYNOPSIS
    Registra os agendamentos diários dos pipelines YouTube e Kwai no
    Agendador de Tarefas do Windows (Task Scheduler).

.DESCRIPTION
    Grade diária configurada:
      - PoliticaDireta_Pipeline_YouTube_Coleta   : 08:00 e 16:00 (todos os dias)
      - PoliticaDireta_Pipeline_YouTube_Publicar : 11:00 e 19:00 (todos os dias)
      - PoliticaDireta_Pipeline_Kwai             : 09:00 e 18:00 (todos os dias)

    Modos suportados para a tarefa PoliticaDireta_Pipeline_YouTube_Publicar:
      - -Modo recuperacao (padrão): publica 2 Shorts/dia (11:30 e 19:30) com --sem-longos
        (pipeline_youtube.py --fase publicar --por-dia 2 --limite 1 --sem-longos).
      - -Modo normal: restaura o fluxo completo padrão
        (pipeline_youtube.py --fase publicar).

    Pode ser executado novamente a qualquer momento para recriar/atualizar as tarefas.
#>

param(
    [ValidateSet("recuperacao", "normal")]
    [string]$Modo = "recuperacao"
)

$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe  = Join-Path $ProjectDir "venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    throw "Python do ambiente virtual não encontrado em: $PythonExe"
}

$SettingsYouTube = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 4)

$SettingsKwai = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)

# Remove tarefa legada única do YouTube, se existir
Unregister-ScheduledTask -TaskName "PoliticaDireta_Pipeline_YouTube" -Confirm:$false -ErrorAction SilentlyContinue

# 1a. Pipeline YouTube (Fase Coleta) — Diariamente às 08:00 e 16:00
$ActionYouTubeColeta = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "pipeline_youtube.py --fase coleta" `
    -WorkingDirectory $ProjectDir

$TriggersYouTubeColeta = @(
    (New-ScheduledTaskTrigger -Daily -At "08:00"),
    (New-ScheduledTaskTrigger -Daily -At "16:00")
)

Register-ScheduledTask `
    -TaskName "PoliticaDireta_Pipeline_YouTube_Coleta" `
    -Description "Pipeline diário Política Direta (YouTube - Coleta): métricas, radar, download, Whisper, Gemini e renderização bruto16x9 (08h e 16h)." `
    -Action $ActionYouTubeColeta `
    -Trigger $TriggersYouTubeColeta `
    -Settings $SettingsYouTube `
    -Force | Out-Null

# 1b. Pipeline YouTube (Fase Publicar) — Diariamente às 11:00 e 19:00
if ($Modo -eq "recuperacao") {
    $ArgumentoYouTubePublicar = "pipeline_youtube.py --fase publicar --por-dia 2 --limite 1 --sem-longos"
    $DescricaoYouTubePublicar = "Pipeline diário Política Direta (YouTube - Publicar [MODO RECUPERAÇÃO]): 2 Shorts/dia (11:30 e 19:30), --sem-longos, ponte Shorts -> Longos (trava 48h) e limpeza (11h e 19h)."
} else {
    $ArgumentoYouTubePublicar = "pipeline_youtube.py --fase publicar"
    $DescricaoYouTubePublicar = "Pipeline diário Política Direta (YouTube - Publicar): publicação de cortes editados, ponte Shorts -> Longos e limpeza (11h e 19h)."
}

$ActionYouTubePublicar = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument $ArgumentoYouTubePublicar `
    -WorkingDirectory $ProjectDir

$TriggersYouTubePublicar = @(
    (New-ScheduledTaskTrigger -Daily -At "11:00"),
    (New-ScheduledTaskTrigger -Daily -At "19:00")
)

Register-ScheduledTask `
    -TaskName "PoliticaDireta_Pipeline_YouTube_Publicar" `
    -Description $DescricaoYouTubePublicar `
    -Action $ActionYouTubePublicar `
    -Trigger $TriggersYouTubePublicar `
    -Settings $SettingsYouTube `
    -Force | Out-Null

# 2. Pipeline Kwai — Diariamente às 09:00 e 18:00
$ActionKwai = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "pipeline_kwai.py" `
    -WorkingDirectory $ProjectDir

$TriggersKwai = @(
    (New-ScheduledTaskTrigger -Daily -At "09:00"),
    (New-ScheduledTaskTrigger -Daily -At "18:00")
)

Register-ScheduledTask `
    -TaskName "PoliticaDireta_Pipeline_Kwai" `
    -Description "Pipeline diário Política Direta (Kwai via ADB/BlueStacks): publicação dos TOP 3 cortes + coleta de métricas (09h e 18h)." `
    -Action $ActionKwai `
    -Trigger $TriggersKwai `
    -Settings $SettingsKwai `
    -Force | Out-Null

Write-Host "`n✅ Tarefas registradas com sucesso no Agendador de Tarefas do Windows! (Modo publicar: $Modo)`n" -ForegroundColor Green

Get-ScheduledTask -TaskName "PoliticaDireta_Pipeline_*" | ForEach-Object {
    $info = Get-ScheduledTaskInfo -TaskName $_.TaskName
    $horarios = ($_.Triggers | ForEach-Object { ([datetime]$_.StartBoundary).ToString("HH:mm") }) -join ", "
    $argumentos = ($_.Actions | ForEach-Object { $_.Arguments }) -join " | "
    [PSCustomObject]@{
        Tarefa       = $_.TaskName
        Estado       = $_.State
        Horarios     = $horarios
        Argumentos   = $argumentos
        ProximaExec  = $info.NextRunTime
    }
} | Format-Table -AutoSize
