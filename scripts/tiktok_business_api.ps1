<#
.SYNOPSIS
Run RedContact TikTok Business API operations from PowerShell.

.DESCRIPTION
This script helps you:
- Validate API health
- Sync and list TikTok Business videos
- Sync and list inbox comments
- Reply to comments by inbox item id

.EXAMPLE
.\scripts\tiktok_business_api.ps1 -Action health

.EXAMPLE
.\scripts\tiktok_business_api.ps1 -Action sync-videos -BusinessId "7620833876889567250"

.EXAMPLE
.\scripts\tiktok_business_api.ps1 -Action list-comments -Limit 20

.EXAMPLE
.\scripts\tiktok_business_api.ps1 -Action reply-comment -ItemId 2 -Message "Gracias por comentar"
#>

[CmdletBinding()]
param(
    [ValidateSet("health", "test-token", "sync-videos", "list-videos", "sync-comments", "list-comments", "reply-comment", "chat-send", "full-flow")]
    [string]$Action = "health",

    [string]$BaseUrl = "http://127.0.0.1:8010",
    [string]$BusinessId = "",
    [int]$MaxVideos = 20,
    [int]$CommentsPerVideo = 20,
    [int]$Limit = 50,
    [int]$ItemId = 0,
    [string]$Message = "Gracias por comentar desde API.",
    [switch]$AutoPickFirstComment,
    [int]$TimeoutSec = 90
)

$ErrorActionPreference = "Stop"

function New-ApiUri {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [hashtable]$Query
    )
    $root = $BaseUrl.TrimEnd("/")
    $p = if ($Path.StartsWith("/")) { $Path } else { "/$Path" }
    if (-not $Query -or $Query.Count -eq 0) { return ("{0}{1}" -f $root, $p) }

    $pairs = @()
    foreach ($k in $Query.Keys) {
        $v = $Query[$k]
        if ($null -eq $v) { continue }
        $pairs += ("{0}={1}" -f [uri]::EscapeDataString([string]$k), [uri]::EscapeDataString([string]$v))
    }
    if ($pairs.Count -eq 0) { return ("{0}{1}" -f $root, $p) }
    return ("{0}{1}?{2}" -f $root, $p, ($pairs -join "&"))
}

function Invoke-Api {
    param(
        [Parameter(Mandatory = $true)][ValidateSet("GET", "POST", "PUT", "DELETE")] [string]$Method,
        [Parameter(Mandatory = $true)][string]$Path,
        [hashtable]$Query,
        [object]$Body
    )

    $uri = New-ApiUri -Path $Path -Query $Query
    Write-Host ""
    Write-Host "[$Method] $uri"

    try {
        if ($PSBoundParameters.ContainsKey("Body") -and $null -ne $Body) {
            $json = $Body | ConvertTo-Json -Depth 30 -Compress
            Write-Host "body: $json"
            $result = Invoke-RestMethod -Uri $uri -Method $Method -ContentType "application/json" -Body $json -TimeoutSec $TimeoutSec
        }
        else {
            $result = Invoke-RestMethod -Uri $uri -Method $Method -TimeoutSec $TimeoutSec
        }
        Write-Host ($result | ConvertTo-Json -Depth 30)
        return $result
    }
    catch {
        $resp = $_.Exception.Response
        if ($resp) {
            $reader = New-Object System.IO.StreamReader($resp.GetResponseStream())
            $raw = $reader.ReadToEnd()
            Write-Host "HTTP error response:" -ForegroundColor Red
            Write-Host $raw -ForegroundColor Red
        }
        throw
    }
}

function Get-FirstCommentItemId {
    $rows = Invoke-Api -Method "GET" -Path "/api/inbox" -Query @{ platform = "tiktok-business"; limit = $Limit }
    if ($rows -is [array]) {
        foreach ($row in $rows) {
            if ($null -ne $row -and $null -ne $row.id) {
                return [int]$row.id
            }
        }
    }
    elseif ($null -ne $rows -and $null -ne $rows.id) {
        return [int]$rows.id
    }
    return 0
}

switch ($Action) {
    "health" {
        Invoke-Api -Method "GET" -Path "/api/health"
        break
    }
    "test-token" {
        Invoke-Api -Method "POST" -Path "/api/accounts/tiktok-business/test-token" -Body @{}
        break
    }
    "sync-videos" {
        $body = @{ max_videos = $MaxVideos }
        if ($BusinessId) { $body.business_id = $BusinessId }
        Invoke-Api -Method "POST" -Path "/api/videos/sync/tiktok-business" -Body $body
        break
    }
    "list-videos" {
        Invoke-Api -Method "GET" -Path "/api/videos" -Query @{ platform = "tiktok-business"; limit = $Limit }
        break
    }
    "sync-comments" {
        $body = @{ max_videos = $MaxVideos; comments_per_video = $CommentsPerVideo }
        if ($BusinessId) { $body.business_id = $BusinessId }
        Invoke-Api -Method "POST" -Path "/api/inbox/sync/tiktok-business" -Body $body
        break
    }
    "list-comments" {
        Invoke-Api -Method "GET" -Path "/api/inbox" -Query @{ platform = "tiktok-business"; limit = $Limit }
        break
    }
    "reply-comment" {
        $targetItemId = $ItemId
        if (($targetItemId -le 0) -and $AutoPickFirstComment) {
            $targetItemId = Get-FirstCommentItemId
            Write-Host "Auto-selected item_id=$targetItemId"
        }
        if ($targetItemId -le 0) {
            throw "ItemId is required. Use -ItemId <id> or -AutoPickFirstComment."
        }
        Invoke-Api -Method "POST" -Path "/api/inbox/$targetItemId/reply/tiktok-business" -Body @{ message = $Message }
        break
    }
    "chat-send" {
        $targetItemId = $ItemId
        if (($targetItemId -le 0) -and $AutoPickFirstComment) {
            $targetItemId = Get-FirstCommentItemId
            Write-Host "Auto-selected item_id=$targetItemId"
        }
        if ($targetItemId -le 0) {
            throw "ItemId is required. Use -ItemId <id> or -AutoPickFirstComment."
        }
        Invoke-Api -Method "POST" -Path "/api/inbox/$targetItemId/messages/send" -Body @{ message = $Message }
        Invoke-Api -Method "GET" -Path "/api/inbox/$targetItemId/messages" -Query @{ limit = 20 }
        break
    }
    "full-flow" {
        Invoke-Api -Method "GET" -Path "/api/health" | Out-Null
        Invoke-Api -Method "POST" -Path "/api/accounts/tiktok-business/test-token" -Body @{} | Out-Null

        $videosBody = @{ max_videos = $MaxVideos }
        if ($BusinessId) { $videosBody.business_id = $BusinessId }
        Invoke-Api -Method "POST" -Path "/api/videos/sync/tiktok-business" -Body $videosBody | Out-Null
        Invoke-Api -Method "GET" -Path "/api/videos" -Query @{ platform = "tiktok-business"; limit = $Limit } | Out-Null

        $commentsBody = @{ max_videos = $MaxVideos; comments_per_video = $CommentsPerVideo }
        if ($BusinessId) { $commentsBody.business_id = $BusinessId }
        Invoke-Api -Method "POST" -Path "/api/inbox/sync/tiktok-business" -Body $commentsBody | Out-Null

        $comments = Invoke-Api -Method "GET" -Path "/api/inbox" -Query @{ platform = "tiktok-business"; limit = $Limit }
        $autoId = 0
        if ($comments -is [array] -and $comments.Count -gt 0) {
            $autoId = [int]$comments[0].id
            Write-Host "First comment item_id=$autoId"
        }

        if ($autoId -gt 0) {
            Invoke-Api -Method "POST" -Path "/api/inbox/$autoId/reply/tiktok-business" -Body @{ message = $Message } | Out-Null
            Invoke-Api -Method "GET" -Path "/api/inbox/$autoId/messages" -Query @{ limit = 20 } | Out-Null
        }
        else {
            Write-Host "No comments found to reply."
        }
        break
    }
}
