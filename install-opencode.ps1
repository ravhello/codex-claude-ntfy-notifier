[CmdletBinding(SupportsShouldProcess = $true)]
param(
  [string]$OpenCodeConfigDir = '',
  [ValidatePattern('^[0-9A-Fa-f]{64}$')][string]$ExpectedPreviousPluginSha256,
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
  param([string]$Path, [switch]$AllowMissing, [switch]$IncludeAcl)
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
    $acl = if ($IncludeAcl) { Get-PluginAcl $Path } else { $null }
    return [pscustomobject]@{ bytes = $bytes; digest = Get-PluginDigest $bytes; acl = $acl }
  } finally { $stream.Dispose() }
}

function Get-PluginDigest {
  param([byte[]]$Bytes)
  $sha = [Security.Cryptography.SHA256]::Create()
  try { return [BitConverter]::ToString($sha.ComputeHash($Bytes)).Replace('-', '') }
  finally { $sha.Dispose() }
}

function Get-PluginAclSections {
  return [Security.AccessControl.AccessControlSections]::Access -bor
    [Security.AccessControl.AccessControlSections]::Owner -bor [Security.AccessControl.AccessControlSections]::Group
}

function Get-PluginAcl {
  param([string]$Path)
  $sections = Get-PluginAclSections
  if ($PSVersionTable.PSEdition -eq 'Core') {
    return [IO.FileSystemAclExtensions]::GetAccessControl([IO.FileInfo]::new($Path), $sections)
  }
  return [IO.File]::GetAccessControl($Path, $sections)
}

function Get-PluginAclIdentity {
  param([Security.AccessControl.FileSecurity]$Acl)
  return [Convert]::ToBase64String($Acl.GetSecurityDescriptorBinaryForm())
}

function Set-PluginStageAcl {
  param([string]$Path, [Security.AccessControl.FileSecurity]$Acl)
  if ((Get-PluginAclIdentity (Get-PluginAcl $Path)) -ceq (Get-PluginAclIdentity $Acl)) { return }
  $descriptor = $Acl.GetSecurityDescriptorBinaryForm()
  if (-not $Acl.AreAccessRulesProtected) {
    # The stage is a sibling and inherits from the same directory. Reapply
    # only explicit rules; copying inherited ACEs as explicit could widen it.
    $raw = [Security.AccessControl.RawSecurityDescriptor]::new($descriptor, 0)
    if ($null -eq $raw.DiscretionaryAcl) { throw 'Refusing to copy an unrestricted plugin ACL.' }
    for ($i = $raw.DiscretionaryAcl.Count - 1; $i -ge 0; $i--) {
      if ($raw.DiscretionaryAcl[$i].AceFlags -band [Security.AccessControl.AceFlags]::Inherited) {
        $raw.DiscretionaryAcl.RemoveAce($i)
      }
    }
    $descriptor = [byte[]]::new($raw.BinaryLength)
    $raw.GetBinaryForm($descriptor, 0)
  }
  $copy = [Security.AccessControl.FileSecurity]::new()
  $copy.SetSecurityDescriptorBinaryForm($descriptor, (Get-PluginAclSections))
  if ($PSVersionTable.PSEdition -eq 'Core') {
    [IO.FileSystemAclExtensions]::SetAccessControl([IO.FileInfo]::new($Path), $copy)
  } else {
    [IO.File]::SetAccessControl($Path, $copy)
  }
}

function Test-PluginSnapshot {
  param([object]$Expected, [object]$Actual)
  return ($null -ne $Actual -and $Expected.digest -ceq $Actual.digest -and
    (Get-PluginAclIdentity $Expected.acl) -ceq (Get-PluginAclIdentity $Actual.acl))
}

function Write-PluginStage {
  param([string]$Path, [object]$Snapshot)
  $owned = $false
  $verified = $false
  try {
    [void](Resolve-LocalPluginPath $Path -AllowMissing)
    $stream = [IO.File]::Open($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    $owned = $true
    $stream.Dispose()
    Set-PluginStageAcl -Path $Path -Acl $Snapshot.acl
    if ((Get-PluginAclIdentity (Get-PluginAcl $Path)) -cne (Get-PluginAclIdentity $Snapshot.acl)) {
      throw 'Could not preserve the existing OpenCode plugin ACL on the staging file.'
    }
    $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $stream.Write($Snapshot.bytes, 0, $Snapshot.bytes.Length); $stream.Flush($true) }
    finally { $stream.Dispose() }
    if (-not (Test-PluginSnapshot $Snapshot (Read-PluginSnapshot $Path -IncludeAcl))) {
      throw 'Could not verify the staged OpenCode plugin bytes and ACL.'
    }
    $verified = $true
  } finally { if ($owned -and -not $verified) { [IO.File]::Delete($Path) } }
}

function Initialize-PluginRename {
  if ($null -ne ([Management.Automation.PSTypeName]'CodexNtfy.OpenCodePluginRename').Type) { return }
  Add-Type -TypeDefinition @'
using System.ComponentModel;
using System.Runtime.InteropServices;
namespace CodexNtfy {
    public static class OpenCodePluginRename {
        [DllImport("kernel32.dll", EntryPoint = "MoveFileExW", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool MoveFileEx(string from, string to, int flags);

        public static void Replace(string from, string to) {
            // ReplaceExisting | WriteThrough. No cross-volume copy fallback.
            if (!MoveFileEx(from, to, 0x1 | 0x8))
                throw new Win32Exception(Marshal.GetLastWin32Error());
        }
    }
}
'@
}

function Move-PluginStageAtomically {
  param([string]$Path, [string]$Target)
  [void](Resolve-LocalPluginPath $Path)
  [void](Resolve-LocalPluginPath $Target -AllowMissing)
  if ([IO.Path]::GetDirectoryName($Path) -ine [IO.Path]::GetDirectoryName($Target)) {
    throw 'The OpenCode plugin stage must share the destination directory.'
  }
  # MoveFileEx preserves the already-verified descriptor instead of merging
  # it with the destination DACL as ReplaceFile can do on Windows.
  [CodexNtfy.OpenCodePluginRename]::Replace($Path, $Target)
}

function Update-VerifiedPlugin {
  param([string]$Target, [object]$Source, [string]$ExpectedDigest)
  $previous = Read-PluginSnapshot $Target -IncludeAcl
  if ($previous.digest -ine $ExpectedDigest) { throw 'The existing OpenCode plugin did not match the authorized prior SHA-256.' }
  Initialize-PluginRename
  $next = [pscustomobject]@{ bytes = $Source.bytes; digest = $Source.digest; acl = $previous.acl }
  $directory = [IO.Path]::GetDirectoryName($Target)
  $prefix = Join-Path $directory ('.codex-ntfy-' + [Guid]::NewGuid().ToString('N'))
  $stage = $prefix + '.tmp'
  $backup = $prefix + '.bak'
  $restore = $prefix + '.restore'
  $ownStage = $false; $ownBackup = $false; $ownRestore = $false
  $published = $false; $committed = $false; $restored = $false
  try {
    Write-PluginStage $stage $next
    $ownStage = $true
    Write-PluginStage $backup $previous
    $ownBackup = $true
    if (-not (Test-PluginSnapshot $previous (Read-PluginSnapshot $Target -IncludeAcl))) {
      throw 'The OpenCode plugin changed before the update; nothing was overwritten.'
    }
    Move-PluginStageAtomically $stage $Target
    $published = $true
    if (-not (Test-PluginSnapshot $next (Read-PluginSnapshot $Target -IncludeAcl))) {
      throw 'The updated OpenCode plugin bytes or ACL could not be verified.'
    }
    $committed = $true
  } finally {
    try {
      if ($published -and -not $committed) {
        $after = Read-PluginSnapshot $Target -IncludeAcl -AllowMissing
        if ($null -ne $after -and $after.digest -ceq $next.digest -and
            (Test-PluginSnapshot $previous (Read-PluginSnapshot $backup -IncludeAcl))) {
          Write-PluginStage $restore $previous
          $ownRestore = $true
          if (Test-PluginSnapshot $after (Read-PluginSnapshot $Target -IncludeAcl -AllowMissing)) {
            Move-PluginStageAtomically $restore $Target
            $restored = Test-PluginSnapshot $previous (Read-PluginSnapshot $Target -IncludeAcl)
          }
        }
      }
    } finally {
      if ($ownStage) { [IO.File]::Delete($stage) }
      if ($ownRestore) { [IO.File]::Delete($restore) }
      if ($ownBackup -and ($committed -or $restored -or -not $published)) { [IO.File]::Delete($backup) }
      elseif ($ownBackup) { Write-Warning "The verified previous OpenCode plugin was preserved at $backup." }
    }
  }
}

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
  throw 'This installer is for the Windows notifier and OpenCode 2.x.'
}
if ($Uninstall -and $PSBoundParameters.ContainsKey('ExpectedPreviousPluginSha256')) {
  throw 'ExpectedPreviousPluginSha256 authorizes an update only, not an uninstall.'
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
$action = if ($Uninstall) { 'Remove the exact managed OpenCode notifier plugin' }
  elseif ($ExpectedPreviousPluginSha256) { 'Install or update the OpenCode notifier plugin with the verified previous hash' }
  else { 'Install the OpenCode notifier plugin' }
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
  $update = $null -ne $current -and $current.digest -cne $source.digest
  if ($update -and ($Uninstall -or -not $ExpectedPreviousPluginSha256 -or $current.digest -ine $ExpectedPreviousPluginSha256)) {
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
  if ($update) {
    Update-VerifiedPlugin -Target $target -Source $source -ExpectedDigest $ExpectedPreviousPluginSha256
  } elseif ($null -eq $current) {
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
