[CmdletBinding(SupportsShouldProcess = $true)]
param(
  [string]$OpenCodeConfigDir = '',
  [switch]$Uninstall
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

function Resolve-LocalPluginPath {
  param([string]$Path, [switch]$Directory, [switch]$AllowMissing)
  if ($Path -notmatch '^[A-Za-z]:[\\/]' -or $Path.Substring(2).Contains(':') -or
      $Path -match '[\x00-\x1f]' -or $Path -match '(?:^|[\\/])\.{1,2}(?:[\\/]|$)') {
    throw 'Expected an absolute local Windows path without navigation or streams.'
  }
  $full = [IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
  if ($full.Length -le 3) { throw 'Refusing to use a drive root.' }
  $cursor = $full
  $leaf = $true
  while ($cursor.Length -gt 3) {
    try { $attributes = [IO.File]::GetAttributes($cursor) }
    catch {
      $cause = $_.Exception
      while ($null -ne $cause.InnerException) { $cause = $cause.InnerException }
      if (-not ($AllowMissing -and ($cause -is [IO.FileNotFoundException] -or $cause -is [IO.DirectoryNotFoundException]))) { throw }
      $cursor = [IO.Path]::GetDirectoryName($cursor)
      $leaf = $false
      continue
    }
    if (($attributes -band [IO.FileAttributes]::ReparsePoint) -or
        [bool]($attributes -band [IO.FileAttributes]::Directory) -ne [bool](-not $leaf -or $Directory)) {
      throw 'Refusing to use a linked path or a path of the wrong type.'
    }
    $item = [IO.Path]::GetFileName($cursor)
    if ($item -match '[ .]$') { throw 'Refusing to use an ambiguous Windows path.' }
    $cursor = [IO.Path]::GetDirectoryName($cursor)
    $leaf = $false
  }
  return $full
}

function Read-PluginSnapshot {
  param([string]$Path, [switch]$AllowMissing)
  [void](Resolve-LocalPluginPath $Path -AllowMissing:$AllowMissing)
  try { $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read) }
  catch [IO.FileNotFoundException] { if ($AllowMissing) { return $null }; throw }
  catch [IO.DirectoryNotFoundException] { if ($AllowMissing) { return $null }; throw }
  try {
    if ($stream.Length -lt 1 -or $stream.Length -gt 1048576) { throw 'Unexpected size for the OpenCode plugin.' }
    $bytes = [byte[]]::new([int]$stream.Length)
    $index = 0
    while ($index -lt $bytes.Length) {
      $count = $stream.Read($bytes, $index, $bytes.Length - $index)
      if ($count -le 0) { throw 'The OpenCode plugin changed while being read.' }
      $index += $count
    }
    return [pscustomobject]@{ bytes = $bytes; digest = Get-PluginDigest $bytes }
  } finally { $stream.Dispose() }
}

function Get-PluginDigest {
  param([byte[]]$Bytes)
  $sha = [Security.Cryptography.SHA256]::Create()
  try { return [BitConverter]::ToString($sha.ComputeHash($Bytes)).Replace('-', '') }
  finally { $sha.Dispose() }
}

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
  throw 'This installer is for the Windows notifier and OpenCode 2.x.'
}
$profilePath = $env:USERPROFILE
if ([string]::IsNullOrWhiteSpace($OpenCodeConfigDir)) {
  $OpenCodeConfigDir = if (-not [string]::IsNullOrWhiteSpace($env:OPENCODE_CONFIG_DIR)) { $env:OPENCODE_CONFIG_DIR }
    elseif (-not [string]::IsNullOrWhiteSpace($env:XDG_CONFIG_HOME)) { Join-Path $env:XDG_CONFIG_HOME 'opencode' }
    else { Join-Path $profilePath '.config\opencode' }
}
$configPath = Resolve-LocalPluginPath $OpenCodeConfigDir -Directory -AllowMissing
$pluginsPath = Resolve-LocalPluginPath (Join-Path $configPath 'plugins') -Directory -AllowMissing
$target = Resolve-LocalPluginPath (Join-Path $pluginsPath 'codex-ntfy-notifier.js') -AllowMissing
$source = Read-PluginSnapshot (Join-Path $PSScriptRoot 'src\opencode-ntfy.js')
$action = if ($Uninstall) { 'Remove the exact managed OpenCode notifier plugin' } else { 'Install the OpenCode notifier plugin' }
if (-not $PSCmdlet.ShouldProcess($target, $action)) { return }

# Keep the operation confined to this leaf. Never rewrite JSONC, and never
# silently replace or remove other bytes at a lookalike path.
$identity = Get-PluginDigest ([Text.Encoding]::UTF8.GetBytes($target.ToLowerInvariant()))
$mutex = [Threading.Mutex]::new($false, ('Local\codex-ntfy-opencode-' + $identity))
$locked = $false
try {
  try { $locked = $mutex.WaitOne(5000) } catch [Threading.AbandonedMutexException] { $locked = $true }
  if (-not $locked) { throw 'Another OpenCode notifier install operation is still running.' }
  $current = Read-PluginSnapshot $target -AllowMissing
  if ($null -ne $current -and $current.digest -cne $source.digest) {
    throw 'A different plugin occupies this path. Use the original release installer to remove its exact file, or review the file manually.'
  }
  if ($Uninstall) {
    if ($null -ne $current) {
      $removed = Join-Path $pluginsPath ('.codex-ntfy-' + [Guid]::NewGuid().ToString('N') + '.removed')
      # Detach the file from discovery before deleting it. Revalidate the
      # detached leaf so a racing edit cannot make us delete unknown bytes.
      [void](Resolve-LocalPluginPath $target)
      [IO.File]::Move($target, $removed)
      try {
        $attested = Read-PluginSnapshot $removed
        if ($attested.digest -cne $source.digest) { throw 'The plugin changed. No file was removed.' }
        [IO.File]::Delete($removed)
      } catch {
        try { [IO.File]::Move($removed, $target) }
        catch { Write-Warning "The moved file was kept at $removed because the original path was not available." }
        throw
      }
      if ($null -ne (Read-PluginSnapshot $target -AllowMissing)) { throw 'Plugin removal could not be verified.' }
    }
    Write-Output 'OpenCode notifier plugin is not installed. No other files were removed.'
    return
  }
  $runtime = Resolve-LocalPluginPath (Join-Path $profilePath '.codex\notify-ntfy.ps1')
  $tokens = $null; $errors = $null
  $ast = [Management.Automation.Language.Parser]::ParseFile($runtime, [ref]$tokens, [ref]$errors)
  if ($errors.Count -ne 0 -or $null -eq $ast.ParamBlock -or
      $ast.ParamBlock.Parameters.Name.VariablePath.UserPath -notcontains 'OpenCodeHook' -or
      $ast.ParamBlock.Parameters.Name.VariablePath.UserPath -notcontains 'ReadStdin') {
    throw 'Install a version of the Windows notifier with OpenCode support first.'
  }
  if ($null -eq $current) {
    [void][IO.Directory]::CreateDirectory($pluginsPath)
    [void](Resolve-LocalPluginPath $pluginsPath -Directory)
    $temporary = Join-Path $pluginsPath ('.codex-ntfy-' + [Guid]::NewGuid().ToString('N') + '.tmp')
    $ownedTemporary = $false
    try {
      $stream = [IO.File]::Open($temporary, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
      $ownedTemporary = $true
      try { $stream.Write($source.bytes, 0, $source.bytes.Length); $stream.Flush($true) }
      finally { $stream.Dispose() }
      if ((Read-PluginSnapshot $temporary).digest -cne $source.digest) { throw 'Could not verify the staged OpenCode plugin.' }
      [void](Resolve-LocalPluginPath $target -AllowMissing)
      # Same-directory move without overwrite; a newly appeared target wins.
      [IO.File]::Move($temporary, $target)
      $ownedTemporary = $false
    } finally { if ($ownedTemporary) { [IO.File]::Delete($temporary) } }
  }
  if ((Read-PluginSnapshot $target).digest -cne $source.digest) { throw 'Could not verify the installed OpenCode plugin.' }
  Write-Output 'OpenCode 2.x notifier plugin installed. OpenCode settings and other plugins were not changed.'
} finally {
  if ($locked) { $mutex.ReleaseMutex() }
  $mutex.Dispose()
}
