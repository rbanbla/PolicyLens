# 공용 스킬 동기화: VibeHub의 /api/shared-skills 피드를 받아
# .claude/skills/<slug>/SKILL.md 와 .codex/skills/<slug>/SKILL.md 로 저장합니다.
# 추가/갱신만 수행하며, 로컬 스킬을 삭제하지 않습니다.

$ErrorActionPreference = "Stop"

function Normalize-HubUrl {
    param([string] $Value)

    if ([string]::IsNullOrWhiteSpace($Value)) {
        return $null
    }

    $normalized = $Value.Trim()
    if (
        ($normalized.StartsWith('"') -and $normalized.EndsWith('"')) -or
        ($normalized.StartsWith("'") -and $normalized.EndsWith("'"))
    ) {
        $normalized = $normalized.Substring(1, $normalized.Length - 2)
    }

    if ([string]::IsNullOrWhiteSpace($normalized) -or $normalized -eq "__MINIAPP_HUB_URL__") {
        return $null
    }

    return $normalized
}

function Get-EnvBaseValue {
    param([string] $Name)

    if (-not (Test-Path -LiteralPath ".env.base")) {
        return $null
    }

    foreach ($line in [System.IO.File]::ReadLines(".env.base")) {
        $trimmed = $line.Trim()
        if ($trimmed.Length -eq 0 -or $trimmed.StartsWith("#")) {
            continue
        }
        if ($trimmed.StartsWith("export ")) {
            $trimmed = $trimmed.Substring(7).TrimStart()
        }

        $prefix = "$Name="
        if ($trimmed.StartsWith($prefix)) {
            return Normalize-HubUrl $trimmed.Substring($prefix.Length)
        }
    }

    return $null
}

$hubUrl = Normalize-HubUrl $env:MINIAPP_HUB_URL
if ([string]::IsNullOrWhiteSpace($hubUrl)) {
    $hubUrl = Get-EnvBaseValue "MINIAPP_HUB_URL"
}
if ([string]::IsNullOrWhiteSpace($hubUrl)) {
    $hubUrl = Get-EnvBaseValue "VITE_MINIAPP_HUB_URL"
}
if ([string]::IsNullOrWhiteSpace($hubUrl)) {
    [Console]::Error.WriteLine("공용 스킬 동기화 건너뜀: MINIAPP_HUB_URL 환경변수와 .env.base Hub URL이 없습니다.")
    exit 0
}

$feedUrl = $hubUrl.TrimEnd("/") + "/api/shared-skills"

try {
    $response = Invoke-WebRequest -Uri $feedUrl -UseBasicParsing -TimeoutSec 15
    $payload = $response.Content
} catch {
    [Console]::Error.WriteLine("공용 스킬 동기화 건너뜀: 피드를 가져오지 못했습니다 ($feedUrl).")
    exit 0
}

try {
    $data = $payload | ConvertFrom-Json
} catch {
    [Console]::Error.WriteLine("공용 스킬 동기화 건너뜀: 피드 응답을 해석할 수 없습니다.")
    exit 0
}

$slugPattern = "^[a-z0-9][a-z0-9-]{0,127}$"
$targets = @(".claude/skills", ".codex/skills")
$skills = @()
if ($null -ne $data -and $null -ne $data.skills) {
    $skills = @($data.skills)
}

$created = 0
$updated = 0
$unchanged = 0
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

foreach ($skill in $skills) {
    if ($null -eq $skill) {
        continue
    }

    $slug = [string]$skill.slug
    $body = $skill.body
    if ($null -eq $body -or -not ($slug -match $slugPattern)) {
        continue
    }

    $nextContent = [string]$body
    if (-not $nextContent.EndsWith("`n")) {
        $nextContent += "`n"
    }

    foreach ($base in $targets) {
        $path = Join-Path (Join-Path $base $slug) "SKILL.md"
        $dir = Split-Path -Parent $path
        if (-not (Test-Path -LiteralPath $dir)) {
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
        }

        if (Test-Path -LiteralPath $path) {
            $currentContent = [System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)
            if ($currentContent -eq $nextContent) {
                $unchanged += 1
                continue
            }
            [System.IO.File]::WriteAllText($path, $nextContent, $utf8NoBom)
            $updated += 1
        } else {
            [System.IO.File]::WriteAllText($path, $nextContent, $utf8NoBom)
            $created += 1
        }
    }
}

Write-Host "공용 스킬 동기화 완료: 추가 $created, 갱신 $updated, 변경없음 $unchanged"
