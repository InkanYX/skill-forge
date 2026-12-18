param([string]$StageName = 'joint-research-lan-20261217')
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'publish-ecom.ps1') -StageName $StageName -ReleasePrefix 'joint-research' -VerificationScript 'verify-joint-research.py' -ExpectedApiPath '/api/market-insights/research/skills' -CompletionMessage 'Joint market research published; health, skill resources, reports and saved model configuration verified.'
