# OpenClaude hook evidence. Loaded only by the explicit compatibility path.
# No settings, network operations, or durable state are handled in this file.

function Resolve-OpenClaudeProfileAlias {
  param([string]$Path)
  if ([string]::IsNullOrWhiteSpace($Path) -or $Path -notmatch '^[A-Za-z]:[\\/]' -or
      $Path.Substring(2).Contains(':') -or $Path -match '(?:^|[\\/])\.{1,2}(?:[\\/]|$)') { return '' }
  try {
    # GetFullPath on Windows expands existing DOS 8.3 components. Attest every
    # existing component first; never accept an alias implemented by a reparse
    # point or an unresolved profile instead.
    $current = $Path.TrimEnd('\','/')
    while ($current.Length -gt 3) {
      $attributes = [IO.File]::GetAttributes($current)
      if (($attributes -band [IO.FileAttributes]::ReparsePoint) -or -not ($attributes -band [IO.FileAttributes]::Directory)) { return '' }
      $current = [IO.Path]::GetDirectoryName($current)
      if ([string]::IsNullOrWhiteSpace($current)) { return '' }
    }
    return [IO.Path]::GetFullPath($Path).TrimEnd('\','/')
  } catch { return '' }
}

function Resolve-OpenClaudeHookTranscript {
  param([string]$TranscriptPath, [string]$SessionId, [string]$ProfileRoot, [switch]$AllowMissing)
  if (-not (Test-AttentionGuid $SessionId) -or [string]::IsNullOrWhiteSpace($ProfileRoot) -or
      [string]::IsNullOrWhiteSpace($TranscriptPath)) { return '' }
  try {
    # OpenClaude stores the root transcript directly beneath a project slug.
    # Reject device paths, streams, navigation, subagent paths, and aliases.
    if ($ProfileRoot -notmatch '^[A-Za-z]:[\\/]' -or $TranscriptPath -notmatch '^[A-Za-z]:[\\/]' -or
        $ProfileRoot.Substring(2).Contains(':') -or $TranscriptPath.Substring(2).Contains(':') -or
        $ProfileRoot -match '(?:^|[\\/])\.{1,2}(?:[\\/]|$)' -or $TranscriptPath -match '(?:^|[\\/])\.{1,2}(?:[\\/]|$)') { return '' }
    $profile = Resolve-OpenClaudeProfileAlias -Path $ProfileRoot
    if ([string]::IsNullOrWhiteSpace($profile)) { return '' }
    $projectsRoot = (Join-Path $profile 'projects').TrimEnd('\', '/')
    $projects = $projectsRoot + '\'
    $full = [IO.Path]::GetFullPath($TranscriptPath)
    if (-not $full.StartsWith($projects, [StringComparison]::OrdinalIgnoreCase)) { return '' }
    $parts = @($full.Substring($projects.Length) -split '[\\/]')
    if ($parts.Count -ne 2 -or [string]::IsNullOrWhiteSpace($parts[0]) -or
        $parts[0] -match '[. ]$' -or $parts[1] -cne ($SessionId + '.jsonl')) { return '' }
    # Non-reparse attestation on the whole existing path, not only the leaf.
    # The first synchronous submit can precede creation of its project folder.
    $drive = [IO.Path]::GetPathRoot($full)
    $segments = @($full.Substring($drive.Length) -split '[\\/]')
    $cursor = $drive
    $missing = $false
    for ($i = 0; $i -lt $segments.Count; $i++) {
      $segment = $segments[$i]
      if ([string]::IsNullOrWhiteSpace($segment) -or $segment -match '[. ]$') { return '' }
      $cursor = Join-Path $cursor $segment
      if ($missing) { continue }
      try {
        $attributes = [IO.File]::GetAttributes($cursor)
      } catch {
        $cause = $_.Exception
        while ($null -ne $cause.InnerException) { $cause = $cause.InnerException }
        if ($AllowMissing -and ($cursor.StartsWith($projects, [StringComparison]::OrdinalIgnoreCase) -or
              [string]::Equals($cursor, $projectsRoot, [StringComparison]::OrdinalIgnoreCase)) -and
            ($cause -is [IO.FileNotFoundException] -or $cause -is [IO.DirectoryNotFoundException])) {
          $missing = $true
          continue
        }
        return ''
      }
      if ($attributes -band [IO.FileAttributes]::ReparsePoint) { return '' }
      if ([bool]($attributes -band [IO.FileAttributes]::Directory) -ne ($i -lt $segments.Count - 1)) { return '' }
    }
    return $full
  } catch { return '' }
}

function Get-OpenClaudeHookMessageText {
  param([object]$Content)
  if ($Content -is [string]) { return ($Content -replace "`r`n?", "`n").Trim() }
  if ($Content -isnot [array]) { return '' }
  $text = New-Object 'Collections.Generic.List[string]'
  foreach ($part in $Content) {
    if ([string](Get-ObjectValue $part 'type' '') -ceq 'text') {
      $value = Get-ObjectValue $part 'text'
      if ($value -isnot [string]) { return '' }
      $text.Add($value)
    }
  }
  return (($text -join "`n") -replace "`r`n?", "`n").Trim()
}

function Test-OpenClaudeControlUser {
  param([object]$Entry, [object]$Content)
  $meta = $Entry.PSObject.Properties['isMeta']
  if ($null -ne $meta -and ($meta.Value -isnot [bool] -or $meta.Value)) { return $true }
  foreach ($name in @('isCompactSummary', 'isVisibleInTranscriptOnly', 'isVirtual', 'isGenerated', 'interruptedByCancel')) {
    $flag = $Entry.PSObject.Properties[$name]
    if ($null -ne $flag -and ($flag.Value -isnot [bool] -or $flag.Value)) { return $true }
  }
  # Native MessageOrigin is absent for keyboard user input. Channel or
  # coordinator-origin messages and tool results are not foreground anchors.
  if ($null -ne (Get-ObjectValue $Entry 'sourceToolAssistantUUID') -or $null -ne (Get-ObjectValue $Entry 'origin')) { return $true }
  foreach ($part in @($Content)) {
    if ([string](Get-ObjectValue $part 'type' '') -ceq 'tool_result') { return $true }
  }
  return $false
}

function Get-OpenClaudeTranscriptEvidence {
  param([string]$TranscriptPath, [string]$SessionId, [string]$ProfileRoot)
  $result = [pscustomobject]@{
    ok = $false; foreground_id = ''; prompt_id = ''; user_text = ''; foreground_timestamp_ms = [int64]0
    assistant_id = ''; assistant_parent_id = ''; assistant_text = ''; assistant_timestamp_ms = [int64]0
    root_tip_id = ''
    kind = 'none'; error_kind = ''; call_id = ''; snapshot_size = [int64]0
  }
  $path = Resolve-OpenClaudeHookTranscript -TranscriptPath $TranscriptPath -SessionId $SessionId -ProfileRoot $ProfileRoot
  if ([string]::IsNullOrWhiteSpace($path)) { return $result }
  try {
    $snapshot = Read-AttentionSnapshot -TranscriptPath $path -Provider claude -MaxBytes 2097152
    if (-not $snapshot.ok -or (Resolve-OpenClaudeHookTranscript -TranscriptPath $path -SessionId $SessionId -ProfileRoot $ProfileRoot) -cne $path) { return $result }
    $nodes = @{}
    $leaf = ''; $physicalLeaf = ''; $latestForeground = ''
    foreach ($frame in $snapshot.frames) {
      if ($frame.invalid) { return $result }
      $entry = $frame.value
      $type = [string](Get-ObjectValue $entry 'type' '')
      if ($type -ceq 'last-prompt') {
        $explicit = $entry.PSObject.Properties['explicit']
        if ($null -ne $explicit -and $explicit.Value -isnot [bool]) { return $result }
        if ($null -ne $explicit -and $explicit.Value) {
          $selected = Get-ObjectValue $entry 'leafUuid'
          if (-not (Test-AttentionGuid $selected)) { return $result }
          $leaf = $selected
        }
        continue
      }
      if ($type -cnotin @('user','assistant','system','attachment')) { continue }
      $sidechain = Get-ObjectValue $entry 'isSidechain'
      if ($sidechain -isnot [bool]) { return $result }
      if ($sidechain) { continue }
      $id = Get-ObjectValue $entry 'uuid'
      $parent = $entry.PSObject.Properties['parentUuid']
      if (-not (Test-AttentionGuid $id) -or [string](Get-ObjectValue $entry 'sessionId' '') -cne $SessionId -or
          $null -ne (Get-ObjectValue $entry 'agentId') -or $null -eq $parent -or
          ($null -ne $parent.Value -and -not (Test-AttentionGuid $parent.Value))) { return $result }
      if ($nodes.ContainsKey($id)) {
        if ($nodes[$id].hash -cne $frame.hash) { return $result }
        # A replay of identical serialized bytes is not a newer root node.
        continue
      }
      $nodes[$id] = $frame
      $physicalLeaf = $id; $leaf = $id
      if ($type -ceq 'user') {
        $message = Get-ObjectValue $entry 'message'
        $content = Get-AttentionValue $message 'content'
        if ([string](Get-ObjectValue $message 'role' '') -cne 'user') { return $result }
        if (-not (Test-OpenClaudeControlUser -Entry $entry -Content $content)) { $latestForeground = $id }
      }
    }
    if ([string]::IsNullOrWhiteSpace($leaf) -or $leaf -cne $physicalLeaf -or [string]::IsNullOrWhiteSpace($latestForeground)) { return $result }
    # Do not let an explicit or implicit abandoned branch replace the newest
    # physical foreground prompt. Only the exact parent chain can prove a turn.
    $seen = @{}
    $chain = New-Object 'Collections.Generic.List[object]'
    $cursor = $leaf
    while (-not [string]::IsNullOrWhiteSpace($cursor)) {
      if ($seen.ContainsKey($cursor) -or -not $nodes.ContainsKey($cursor)) { return $result }
      $seen[$cursor] = $true
      $entry = $nodes[$cursor].value
      $chain.Add($entry)
      if ($cursor -ceq $latestForeground) { break }
      $parentId = [string](Get-ObjectValue $entry 'parentUuid' '')
      if (-not [string]::IsNullOrWhiteSpace($parentId) -and $nodes.ContainsKey($parentId) -and
          [int]$nodes[$parentId].order -ge [int]$nodes[$cursor].order) { return $result }
      $cursor = $parentId
    }
    if ($cursor -cne $latestForeground) { return $result }
    $foreground = $nodes[$cursor].value
    $prompt = Get-ObjectValue $foreground 'promptId'
    $user = Get-AttentionValue (Get-ObjectValue $foreground 'message') 'content'
    $userText = Get-OpenClaudeHookMessageText -Content $user
    $userTime = Get-LifecycleTimestampUnixMs -Envelope $foreground
    if (-not (Test-AttentionGuid $prompt) -or [string]::IsNullOrWhiteSpace($userText) -or $userTime -le 0) { return $result }
    $result.foreground_id = $cursor; $result.prompt_id = $prompt
    $result.user_text = $userText; $result.foreground_timestamp_ms = $userTime
    $result.snapshot_size = [int64]$snapshot.size; $result.ok = $true; $result.root_tip_id = $cursor
    if ($chain.Count -eq 1) { return $result }
    $result.kind = 'other'

    # UI bookkeeping can trail the assistant but only along the current chain.
    # Never skip a tool result, fabricated 'idle' entry, or continuation input.
    $tipIndex = -1
    for ($i = 0; $i -lt $chain.Count - 1; $i++) {
      $node = $chain[$i]
      $nodeType = [string](Get-ObjectValue $node 'type' '')
      $attachment = Get-ObjectValue $node 'attachment'
      $benignSystem = $nodeType -ceq 'system' -and [string](Get-ObjectValue $node 'subtype' '') -cin @('turn_duration','informational')
      if ($nodeType -ceq 'system' -and [string](Get-ObjectValue $node 'subtype' '') -ceq 'stop_hook_summary') {
        # Native query/stopHooks.ts writes a summary after running Stop. A
        # blocking decision or hook error is not harmless bookkeeping.
        $blocked = Get-ObjectValue $node 'preventedContinuation'
        $hookErrors = Get-AttentionValue $node 'hookErrors'
        $reason = Get-ObjectValue $node 'stopReason'
        $benignSystem = $blocked -is [bool] -and -not $blocked -and
          $hookErrors -is [array] -and $hookErrors.Count -eq 0 -and
          ($null -eq $reason -or ($reason -is [string] -and $reason -ceq ''))
      }
      $benignStopAttachment = $nodeType -ceq 'attachment' -and [string](Get-ObjectValue $attachment 'type' '') -ceq 'hook_success' -and
        [string](Get-ObjectValue $attachment 'hookEvent' '') -ceq 'Stop' -and
        (Get-ObjectValue $attachment 'exitCode') -is [int] -and (Get-ObjectValue $attachment 'exitCode') -eq 0
      if ($benignSystem -or $benignStopAttachment) { continue }
      $result.root_tip_id = [string](Get-ObjectValue $node 'uuid' '')
      if ($nodeType -cne 'assistant') { return $result }
      $tipIndex = $i
      break
    }
    if ($tipIndex -lt 0) { return $result }
    $tip = $chain[$tipIndex]
    $message = Get-ObjectValue $tip 'message'
    $content = Get-AttentionValue $message 'content'
    $assistantTime = Get-LifecycleTimestampUnixMs -Envelope $tip
    $virtual = Get-ObjectValue $tip 'isVirtual'
    if (($null -ne $virtual -and ($virtual -isnot [bool] -or $virtual)) -or
        [string](Get-ObjectValue $message 'role' '') -cne 'assistant' -or $content -isnot [array] -or
        $assistantTime -lt $userTime -or (@($content | Where-Object { $null -eq $_ -or $_ -isnot [Management.Automation.PSCustomObject] }).Count -gt 0)) { return $result }
    $tools = @{}; $toolIds = @{}; $background = $false
    # Validate tool use/result identities in causal order. Otherwise a final
    # text could be followed by live background work outside the foreground UI.
    for ($i = $chain.Count - 2; $i -ge $tipIndex; $i--) {
      $node = $chain[$i]
      $nodeType = [string](Get-ObjectValue $node 'type' '')
      if ($nodeType -ceq 'attachment') {
        $attachment = Get-ObjectValue $node 'attachment'
        if ([string](Get-ObjectValue $attachment 'type' '') -cin @('task_notification','task_started','team_context','teammate_mailbox','cron','cron_trigger')) { $background = $true }
        continue
      }
      if ($nodeType -cnotin @('assistant','user')) { continue }
      $nodeMessage = Get-ObjectValue $node 'message'
      if ([string](Get-ObjectValue $nodeMessage 'role' '') -cne $nodeType) { return $result }
      $parts = Get-AttentionValue $nodeMessage 'content'
      if ($parts -isnot [array]) { continue }
      foreach ($p in $parts) {
        $blockType = [string](Get-ObjectValue $p 'type' '')
        if ($nodeType -ceq 'assistant' -and $blockType -ceq 'tool_use') {
          $call = Get-ObjectValue $p 'id'
          $name = Get-ObjectValue $p 'name'
          if (-not (Test-AttentionOpaqueId $call) -or $name -isnot [string] -or $tools.ContainsKey($call)) { return $result }
          $tools[$call] = $name; $toolIds[$call] = $false
          $params = Get-ObjectValue $p 'input'
          $backgroundInput = Get-ObjectValue $params 'run_in_background'
          if ($name -cin @('TeamCreate','CronCreate','Monitor') -or
              ($null -ne $backgroundInput -and ($backgroundInput -isnot [bool] -or $backgroundInput))) { $background = $true }
        } elseif ($nodeType -ceq 'user' -and $blockType -ceq 'tool_result') {
          $call = Get-ObjectValue $p 'tool_use_id'
          if (-not (Test-AttentionOpaqueId $call) -or -not $toolIds.ContainsKey($call) -or $toolIds[$call]) { return $result }
          $toolIds[$call] = $true
          $toolResult = Get-ObjectValue $node 'toolUseResult'
          if (-not [string]::IsNullOrWhiteSpace([string](Get-ObjectValue $toolResult 'backgroundTaskId' '')) -or
              [string](Get-ObjectValue $toolResult 'status' '') -cin @('async_launched','running','backgrounded') -or
              (Get-ObjectValue $toolResult 'backgroundedByUser') -eq $true -or
              (Get-ObjectValue $toolResult 'assistantAutoBackgrounded') -eq $true) { $background = $true }
        }
      }
    }
    $outstanding = @($toolIds.Keys | Where-Object { -not $toolIds[$_] })
    $tipCalls = @($content | Where-Object { [string](Get-ObjectValue $_ 'type' '') -ceq 'tool_use' })
    $isApiError = Get-ObjectValue $tip 'isApiErrorMessage'
    if ($null -ne $isApiError -and $isApiError -isnot [bool]) { return $result }
    $result.assistant_id = [string](Get-ObjectValue $tip 'uuid' '')
    $result.assistant_parent_id = [string](Get-ObjectValue $tip 'parentUuid' '')
    $result.assistant_timestamp_ms = $assistantTime
    if ($isApiError) {
      $errorKind = Get-ObjectValue $tip 'error' 'unknown'
      $transient = Get-ObjectValue $tip 'apiErrorIsTransient'
      if (-not $background -and $outstanding.Count -eq 0 -and $tipCalls.Count -eq 0 -and
          ($null -eq $transient -or ($transient -is [bool] -and -not $transient)) -and
          [string](Get-ObjectValue $message 'stop_reason' '') -cin @('refusal','stop_sequence') -and
          $errorKind -is [string] -and $errorKind -cin @('rate_limit','authentication_failed','oauth_org_not_allowed','account_on_hold','billing_error','invalid_request','model_not_found','server_error','max_output_tokens','cloud_credential_error','unknown')) {
        $result.kind = 'error'; $result.error_kind = $errorKind
      }
      return $result
    }
    if ($outstanding.Count -eq 1 -and $tipCalls.Count -eq 1 -and $tools[$outstanding[0]] -ceq 'AskUserQuestion' -and
        [string](Get-ObjectValue $tipCalls[0] 'id' '') -ceq $outstanding[0] -and [string](Get-ObjectValue $message 'stop_reason' '') -ceq 'tool_use') {
      $result.kind = 'question'; $result.call_id = $outstanding[0]
      return $result
    }
    if (-not $background -and $outstanding.Count -eq 0 -and $tipCalls.Count -eq 0 -and
        [string](Get-ObjectValue $message 'stop_reason' '') -cin @('end_turn','stop_sequence')) {
      $finalText = Get-OpenClaudeHookMessageText -Content $content
      if (-not [string]::IsNullOrWhiteSpace($finalText)) { $result.kind = 'final'; $result.assistant_text = $finalText }
    }
    return $result
  } catch { return $result }
}
