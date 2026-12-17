[CmdletBinding(SupportsShouldProcess = $true)]
param(
  [string]$OpenClaudeHome = (Join-Path $env:USERPROFILE '.openclaude'),
  [string]$NotifierPath = (Join-Path $env:USERPROFILE '.codex\notify-ntfy.ps1'),
  [switch]$Uninstall
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$utf8 = [Text.UTF8Encoding]::new($false, $true)

function Resolve-LocalPath {
  param([string]$Path, [switch]$Directory, [switch]$AllowMissingLeaf)
  if ($Path -notmatch '^[A-Za-z]:[\\/]' -or $Path -match '[\x00-\x1f]') { throw 'Expected an absolute local Windows path.' }
  $fullPath = [IO.Path]::GetFullPath($Path)
  if (($fullPath.Length -gt 3 -and $fullPath.EndsWith('\')) -or $fullPath.Substring(2).Contains(':')) {
    throw 'Expected a canonical file or directory path without a stream suffix.'
  }
  $check = $fullPath
  $first = $true
  while (-not [string]::IsNullOrWhiteSpace($check)) {
    try { $item = Get-Item -LiteralPath $check -Force -ErrorAction Stop }
    catch [Management.Automation.ItemNotFoundException] {
      if (-not ($first -and $AllowMissingLeaf)) { throw }
      $item = $null
    }
    if ($null -ne $item) {
      if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
          ($item.PSIsContainer -ne [bool]($Directory -or -not $first))) {
        throw 'A selected settings path is a link or has an unexpected file type.'
      }
    }
    if ($check.Length -le 3) { break }
    $check = [IO.Path]::GetDirectoryName($check)
    $first = $false
  }
  return $fullPath
}

function Quote-BashLiteral {
  param([string]$Value)
  $quote = [string][char]39
  $escapedQuote = -join @([char]39, [char]34, [char]39, [char]34, [char]39)
  return ($quote + $Value.Replace($quote, $escapedQuote) + $quote)
}

function ConvertTo-GitBashExecutablePath {
  param([string]$Path)
  return '/' + $Path.Substring(0, 1).ToLowerInvariant() + $Path.Substring(2).Replace('\', '/')
}

function Get-SettingsAcl {
  param([string]$Path)
  $sections = [Security.AccessControl.AccessControlSections]::Access -bor
    [Security.AccessControl.AccessControlSections]::Owner -bor [Security.AccessControl.AccessControlSections]::Group
  if ($PSVersionTable.PSEdition -eq 'Core') {
    return [IO.FileSystemAclExtensions]::GetAccessControl([IO.FileInfo]::new($Path), $sections)
  }
  return [IO.File]::GetAccessControl($Path, $sections)
}

function Get-SettingsSddl {
  param([Security.AccessControl.FileSecurity]$Acl)
  $sections = [Security.AccessControl.AccessControlSections]::Access -bor
    [Security.AccessControl.AccessControlSections]::Owner -bor [Security.AccessControl.AccessControlSections]::Group
  return $Acl.GetSecurityDescriptorSddlForm($sections)
}

function Set-SettingsAcl {
  param([string]$Path, [Security.AccessControl.FileSecurity]$Acl)
  # Native .NET APIs avoid a dependency on Get-Acl/Set-Acl autoload when
  # Git Bash or PowerShell 7 inherits a module path into Windows PS 5.1.
  # FileSecurity read from disk has no modified sections. Populate a new
  # descriptor so the native setter writes the DACL even when the source's
  # original ACL was already protected, as is common under .codex.
  $current = Get-SettingsAcl $Path
  if ((Get-SettingsSddl $current) -ceq (Get-SettingsSddl $Acl)) { return }
  $sections = if ($null -ne $Acl.GetOwner([Security.Principal.SecurityIdentifier])) {
    [Security.AccessControl.AccessControlSections]::Access -bor
      [Security.AccessControl.AccessControlSections]::Owner -bor [Security.AccessControl.AccessControlSections]::Group
  } else { [Security.AccessControl.AccessControlSections]::Access }
  $descriptor = $Acl.GetSecurityDescriptorBinaryForm()
  if (-not $Acl.AreAccessRulesProtected) {
    # Windows inherits the staging file's ACEs from this same directory. Do
    # not submit the inherited ACEs as explicit rules to the setter, which
    # would re-inherit the parent ACEs and could duplicate/widen them. Only
    # publish if the exact original descriptor is observed after staging.
    $raw = [Security.AccessControl.RawSecurityDescriptor]::new($descriptor, 0)
    if ($null -eq $raw.DiscretionaryAcl) { throw 'Refusing to copy an unrestricted settings ACL.' }
    for ($i = $raw.DiscretionaryAcl.Count - 1; $i -ge 0; $i--) {
      # Use the CLR indexer explicitly: PS5's collection index adapter can
      # pass the enum or the ACE through an invalid implicit cast.
      $ace = $raw.DiscretionaryAcl.get_Item($i)
      if (([int]$ace.AceFlags -band [int][Security.AccessControl.AceFlags]::Inherited) -ne 0) {
        $raw.DiscretionaryAcl.RemoveAce($i)
      }
    }
    $descriptor = [byte[]]::new($raw.BinaryLength)
    $raw.GetBinaryForm($descriptor, 0)
  }
  $copy = [Security.AccessControl.FileSecurity]::new()
  $copy.SetSecurityDescriptorBinaryForm($descriptor, $sections)
  if ($PSVersionTable.PSEdition -eq 'Core') {
    [IO.FileSystemAclExtensions]::SetAccessControl([IO.FileInfo]::new($Path), $copy)
  } else {
    [IO.File]::SetAccessControl($Path, $copy)
  }
}

function Get-SettingsBytes {
  param([string]$Path)
  [void](Resolve-LocalPath $Path -AllowMissingLeaf)
  try {
    $f = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, ([IO.FileShare]::Read -bor [IO.FileShare]::Delete))
  } catch [IO.FileNotFoundException] { return [pscustomobject]@{ exists = $false; bytes = [byte[]]@(); acl = $null } }
  try {
    if ($f.Length -gt 4194304) { throw 'OpenClaude settings exceed the safe edit limit.' }
    $buffer = [byte[]]::new([int]$f.Length)
    $n = 0
    while ($n -lt $buffer.Length) {
      $read = $f.Read($buffer, $n, $buffer.Length - $n)
      if ($read -le 0) { throw 'OpenClaude settings changed during the read.' }
      $n += $read
    }
    $acl = Get-SettingsAcl $Path
    return [pscustomobject]@{ exists = $true; bytes = $buffer; acl = $acl }
  } finally { $f.Dispose() }
}

function Test-SettingsSnapshot {
  param([object]$Left, [object]$Right)
  return $Left.exists -eq $Right.exists -and (
    -not $Left.exists -or (
      [Convert]::ToBase64String($Left.bytes) -ceq [Convert]::ToBase64String($Right.bytes) -and
      (Get-SettingsSddl $Left.acl) -ceq (Get-SettingsSddl $Right.acl)))
}

function Write-SettingsStage {
  param([string]$Path, [byte[]]$Bytes, [Security.AccessControl.FileSecurity]$Acl, [bool]$ExactAcl)
  [void](Resolve-LocalPath $Path -AllowMissingLeaf)
  $own = $false; $good = $false
  try {
    $stream = [IO.File]::Open($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    $own = $true
    $stream.Dispose()
    Set-SettingsAcl $Path $Acl
    $expectedAcl = Get-SettingsAcl $Path
    if (($ExactAcl -and (Get-SettingsSddl $expectedAcl) -cne (Get-SettingsSddl $Acl)) -or
        (-not $ExactAcl -and -not $expectedAcl.AreAccessRulesProtected)) { throw 'Could not preserve a private settings ACL.' }
    $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $stream.Write($Bytes, 0, $Bytes.Length); $stream.Flush($true) } finally { $stream.Dispose() }
    $expected = [pscustomobject]@{ exists = $true; bytes = $Bytes; acl = $expectedAcl }
    if (-not (Test-SettingsSnapshot $expected (Get-SettingsBytes $Path))) { throw 'OpenClaude settings staging could not be verified.' }
    $good = $true
    return $expected
  } finally { if ($own -and -not $good) { [IO.File]::Delete($Path) } }
}

function Initialize-SettingsRename {
  if ($null -eq ([Management.Automation.PSTypeName]'CodexNtfy.OpenClaudeSettingsRename').Type) {
    Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
namespace CodexNtfy {
    public static class OpenClaudeSettingsRename {
        [DllImport("kernel32.dll", EntryPoint = "MoveFileExW", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool MoveFileEx(string from, string to, int flags);

        public static void Move(string from, string to, bool overwrite) {
            const int WriteThrough = 0x8;
            const int ReplaceExisting = 0x1;
            if (!MoveFileEx(from, to, WriteThrough | (overwrite ? ReplaceExisting : 0))) {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
        }
    }
}
'@
  }
}

function Move-SettingsStageAtomically {
  param([string]$Source, [string]$Target, [switch]$Overwrite)
  # Same-directory, same-volume move only. Unlike ReplaceFile, MoveFileEx
  # relocates the already-attested file and does not merge its DACL with the
  # destination's descriptor. Never permit a cross-volume copy fallback.
  [void](Resolve-LocalPath $Source)
  [void](Resolve-LocalPath $Target -AllowMissingLeaf)
  if ([IO.Path]::GetDirectoryName($Source) -ine [IO.Path]::GetDirectoryName($Target)) {
    throw 'OpenClaude settings must be published from the same directory.'
  }
  [CodexNtfy.OpenClaudeSettingsRename]::Move($Source, $Target, [bool]$Overwrite)
}

function New-PrivateSettingsAcl {
  $acl = [Security.AccessControl.FileSecurity]::new()
  $acl.SetAccessRuleProtection($true, $false)
  $user = [Security.Principal.WindowsIdentity]::GetCurrent().User
  foreach ($id in @($user, [Security.Principal.SecurityIdentifier]::new('S-1-5-18'), [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))) {
    $rule = [Security.AccessControl.FileSystemAccessRule]::new($id, 'FullControl', 'Allow')
    $acl.AddAccessRule($rule)
  }
  return $acl
}

function Test-OwnedHandler {
  param([object]$Handler, [string]$Command)
  if ($Handler -isnot [Management.Automation.PSCustomObject]) { return $false }
  $type = $Handler.PSObject.Properties['type']
  $shell = $Handler.PSObject.Properties['shell']
  $handlerCommand = $Handler.PSObject.Properties['command']
  return $null -ne $type -and $type.Value -ceq 'command' -and
    $null -ne $shell -and $shell.Value -ceq 'bash' -and
    $null -ne $handlerCommand -and $handlerCommand.Value -ceq $Command
}

function Test-PotentialOpenClaudeNotifierHandler {
  param([object]$Handler)
  if ($Handler -isnot [Management.Automation.PSCustomObject]) { return $false }
  $command = $Handler.PSObject.Properties['command']
  return $null -ne $command -and $command.Value -is [string] -and
    $command.Value -match '(?:^|\s)-OpenClaudeHook(?:\s|$)'
}

function Get-RuntimeFileDigest {
  param([string]$Path)
  [void](Resolve-LocalPath $Path)
  $inputFile = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
  try {
    if ($inputFile.Length -gt 4194304) { throw 'OpenClaude helper exceeds the safe read limit.' }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($inputFile)).Replace('-', '') }
    finally { $sha.Dispose() }
  } finally { $inputFile.Dispose() }
}

function Ensure-RuntimeHelper {
  param([string]$Runtime)
  $source = Resolve-LocalPath (Join-Path $PSScriptRoot 'src\openclaude-hooks.ps1')
  $target = Resolve-LocalPath (Join-Path ([IO.Path]::GetDirectoryName($Runtime)) 'openclaude-hooks.ps1') -AllowMissingLeaf
  $expected = Get-RuntimeFileDigest $source
  if ([IO.File]::Exists($target)) {
    if ((Get-RuntimeFileDigest $target) -cne $expected) {
      throw 'The installed OpenClaude helper is from a different version. Update with install.ps1 before registering hooks.'
    }
    return
  }
  # Never overwrite an adjacent helper potentially used by a different
  # profile. Concurrent bootstrap installers may only publish equal bytes.
  $tempHelper = Join-Path ([IO.Path]::GetDirectoryName($target)) ('.openclaude-helper.' + [Guid]::NewGuid().ToString('N') + '.tmp')
  $own = $false
  try {
    $stream = [IO.File]::Open($tempHelper, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    $own = $true
    try {
      $helperSource = [IO.File]::Open($source, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
      try {
        if ($helperSource.Length -gt 4194304) { throw 'OpenClaude helper exceeds the safe copy limit.' }
        $helperSource.CopyTo($stream)
      } finally { $helperSource.Dispose() }
      $stream.Flush($true)
    } finally { $stream.Dispose() }
    $runtimeAcl = Get-SettingsAcl $Runtime
    Set-SettingsAcl $tempHelper $runtimeAcl
    if ((Get-SettingsSddl (Get-SettingsAcl $tempHelper)) -cne (Get-SettingsSddl $runtimeAcl) -or
        (Get-RuntimeFileDigest $tempHelper) -cne $expected) {
      throw 'Could not verify the staged OpenClaude helper.'
    }
    [void](Resolve-LocalPath $target -AllowMissingLeaf)
    try { [IO.File]::Move($tempHelper, $target); $own = $false }
    catch [IO.IOException] { if (-not [IO.File]::Exists($target)) { throw } }
    [void](Resolve-LocalPath $target)
    if ((Get-RuntimeFileDigest $target) -cne $expected -or
        (Get-SettingsSddl (Get-SettingsAcl $target)) -cne (Get-SettingsSddl $runtimeAcl)) {
      throw 'Could not verify the installed OpenClaude helper.'
    }
  } finally { if ($own) { [IO.File]::Delete($tempHelper) } }
}

$homePath = Resolve-LocalPath $OpenClaudeHome -Directory
$runtime = Resolve-LocalPath $NotifierPath -AllowMissingLeaf:$Uninstall
$psExe = Resolve-LocalPath (Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe')
if (-not $Uninstall) {
  # A hook registered against a pre-upgrade runtime would be nonfunctional.
  $tokens = $null; $errors = $null
  $ast = [Management.Automation.Language.Parser]::ParseFile($runtime, [ref]$tokens, [ref]$errors)
  if ($errors.Count -ne 0 -or $null -eq $ast.ParamBlock -or
      ($ast.ParamBlock.Parameters.Name.VariablePath.UserPath -notcontains 'OpenClaudeHook') -or
      ($ast.ParamBlock.Parameters.Name.VariablePath.UserPath -notcontains 'OpenClaudeHome')) {
    throw 'Install a version of the notifier with OpenClaude support first.'
  }
}

# OpenClaude pipes a UTF-8 JSON line and may intentionally leave stdin open
# for interactive hook questions. A native child of Git Bash inherits that
# pipe; invoking it inside another PowerShell can consume/remap the pipe.
# This hook is observational: even an unexpected runtime exit 2 must never
# block a prompt or compete with the user's own completion guard.
$bashExe = Quote-BashLiteral (ConvertTo-GitBashExecutablePath $psExe)
$runtimeArg = Quote-BashLiteral $runtime
$homeArg = Quote-BashLiteral $homePath
$command = "MSYS2_ARG_CONV_EXCL='*' $bashExe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $runtimeArg -OpenClaudeHook -OpenClaudeHome $homeArg -ReadStdin; test `$? -eq 0"
$settingsPath = Resolve-LocalPath (Join-Path $homePath 'settings.json') -AllowMissingLeaf
$operation = if ($Uninstall) { 'Remove the exact managed OpenClaude notifier hooks' } else { 'Register OpenClaude notifier hooks' }
if (-not $PSCmdlet.ShouldProcess($settingsPath, $operation)) { return }

$lockPath = Resolve-LocalPath (Join-Path $homePath '.codex-ntfy-settings.lock') -AllowMissingLeaf
try { $lock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None) }
catch [IO.IOException] { throw 'OpenClaude notifier settings are already being edited; try again after the other installer exits.' }
try {
  [void](Resolve-LocalPath $lockPath)
  $before = Get-SettingsBytes $settingsPath
  if ($Uninstall -and -not $before.exists) { return }
  if ($before.exists) {
    try {
      $text = $utf8.GetString($before.bytes).TrimStart([char]0xfeff)
      if (-not $text.TrimStart().StartsWith('{', [StringComparison]::Ordinal)) { throw 'Expected JSON object.' }
      $document = ConvertFrom-Json -InputObject $text -ErrorAction Stop
    } catch { throw 'OpenClaude settings are not a readable UTF-8 JSON object; nothing was changed.' }
  } else { $document = [pscustomobject][ordered]@{} }
  if ($document -isnot [Management.Automation.PSCustomObject]) { throw 'Expected OpenClaude settings to be a JSON object; nothing was changed.' }
  $hooksDisabled = $document.PSObject.Properties['disableAllHooks']
  if (-not $Uninstall -and $null -ne $hooksDisabled -and (
      $hooksDisabled.Value -isnot [bool] -or $hooksDisabled.Value)) {
    throw 'This OpenClaude profile disables hooks. Its isolation setting was not changed.'
  }

  $hooks = $document.PSObject.Properties['hooks']
  if ($null -eq $hooks) {
    if ($Uninstall) { return }
    $document | Add-Member -NotePropertyName 'hooks' -NotePropertyValue ([pscustomobject][ordered]@{})
    $hooks = $document.PSObject.Properties['hooks']
  } elseif ($hooks.Value -isnot [Management.Automation.PSCustomObject]) { throw 'OpenClaude hooks must be a JSON object; nothing was changed.' }
  $template = [ordered]@{ UserPromptSubmit = ''; Stop = ''; StopFailure = ''; Notification = 'idle_prompt|permission_prompt' }
  $original = $document | ConvertTo-Json -Depth 100 -Compress
  foreach ($event in $template.Keys) {
    $eventProperty = $hooks.Value.PSObject.Properties[$event]
    if ($null -eq $eventProperty -and $Uninstall) { continue }
    if ($null -ne $eventProperty -and $eventProperty.Value -isnot [array]) { throw "OpenClaude hooks.$event must be an array; nothing was changed." }
    $groups = [Collections.Generic.List[object]]::new()
    $removed = $false
    if ($null -ne $eventProperty) {
      foreach ($group in $eventProperty.Value) {
        $handlers = if ($group -is [Management.Automation.PSCustomObject]) { $group.PSObject.Properties['hooks'] } else { $null }
        if ($null -eq $handlers -or $handlers.Value -isnot [array]) {
          $groups.Add($group); continue
        }
        if (-not $Uninstall) {
          foreach ($candidate in $handlers.Value) {
            if ((Test-PotentialOpenClaudeNotifierHandler $candidate) -and
                -not (Test-OwnedHandler -Handler $candidate -Command $command)) {
              throw 'This profile already references a different OpenClaude notifier command. Remove it with the original -NotifierPath or review it manually; nothing was changed.'
            }
          }
        }
        $others = @($handlers.Value | Where-Object { -not (Test-OwnedHandler -Handler $_ -Command $command) })
        if ($others.Count -ne $handlers.Value.Count) {
          $removed = $true
          $handlers.Value = $others
          if ($others.Count -eq 0 -and @($group.PSObject.Properties | Where-Object Name -NotIn @('hooks', 'matcher')).Count -eq 0) { continue }
        }
        $groups.Add($group)
      }
    }
    if (-not $Uninstall) {
      $handler = [pscustomobject][ordered]@{ type = 'command'; command = $command; shell = 'bash'; timeout = 30; async = $false }
      $group = [ordered]@{ hooks = @($handler) }
      if ($template[$event]) { $group['matcher'] = $template[$event] }
      $groups.Add([pscustomobject]$group)
    }
    if ($null -eq $eventProperty) { $hooks.Value | Add-Member -NotePropertyName $event -NotePropertyValue @($groups.ToArray()) }
    elseif ($Uninstall -and $removed -and $groups.Count -eq 0) { $hooks.Value.PSObject.Properties.Remove($event) }
    else { $eventProperty.Value = @($groups.ToArray()) }
  }
  $result = $document | ConvertTo-Json -Depth 100
  if (-not $Uninstall) { Ensure-RuntimeHelper -Runtime $runtime }
  if ($original -ceq ($document | ConvertTo-Json -Depth 100 -Compress)) { return }

  # Flush same-directory stages with verified ACLs before publishing. The
  # independent exact backup must survive until replace/rollback readback.
  $suffix = [Guid]::NewGuid().ToString('N')
  $temp = Join-Path $homePath ".codex-ntfy-settings.$suffix.tmp"
  $backup = Join-Path $homePath ".codex-ntfy-settings.$suffix.bak"
  $ownTemp = $false; $ownBackup = $false; $replaced = $false; $validated = $false
  try {
    # Do not place cold C# compilation between the final read and rename.
    Initialize-SettingsRename
    $acl = if ($before.exists) { $before.acl } else { New-PrivateSettingsAcl }
    $payload = $utf8.GetBytes($result + [Environment]::NewLine)
    $stage = Write-SettingsStage $temp $payload $acl $before.exists
    $ownTemp = $true
    if ($before.exists) {
      [void](Write-SettingsStage $backup $before.bytes $before.acl $true)
      $ownBackup = $true
    }
    if (-not (Test-SettingsSnapshot $before (Get-SettingsBytes $settingsPath))) {
      throw 'OpenClaude settings changed during installation; nothing was overwritten.'
    }
    Move-SettingsStageAtomically -Source $temp -Target $settingsPath -Overwrite:$before.exists
    $replaced = $true
    $after = Get-SettingsBytes $settingsPath
    if (-not $after.exists -or [Convert]::ToBase64String($after.bytes) -cne [Convert]::ToBase64String($payload)) {
      throw 'OpenClaude settings replacement bytes could not be verified.'
    }
    if ((Get-SettingsSddl $after.acl) -cne (Get-SettingsSddl $stage.acl)) { throw 'OpenClaude settings replacement ACL could not be verified.' }
    if ($before.exists -and -not (Test-SettingsSnapshot $before (Get-SettingsBytes $backup))) {
      throw 'OpenClaude settings backup could not be verified.'
    }
    $validated = $true
  } finally {
    if ($replaced -and -not $validated) {
      $recovery = Get-SettingsBytes $settingsPath
      if ($recovery.exists -and [Convert]::ToBase64String($recovery.bytes) -ceq [Convert]::ToBase64String($payload)) {
        if ($before.exists) {
          $restore = Join-Path $homePath ".codex-ntfy-settings.$suffix.restore"
          $ownRestore = $false
          try {
            if (-not (Test-SettingsSnapshot $before (Get-SettingsBytes $backup))) { throw 'Original OpenClaude settings backup has changed.' }
            [void](Write-SettingsStage $restore $before.bytes $before.acl $true)
            $ownRestore = $true
            if (-not (Test-SettingsSnapshot $recovery (Get-SettingsBytes $settingsPath))) {
              throw 'OpenClaude settings changed during rollback; the original backup was preserved.'
            }
            Move-SettingsStageAtomically -Source $restore -Target $settingsPath -Overwrite
            if (-not (Test-SettingsSnapshot $before (Get-SettingsBytes $settingsPath))) {
              throw 'OpenClaude settings could not be re-attested after rollback; the original backup was preserved.'
            }
            [IO.File]::Delete($backup)
          } finally {
            if ($ownRestore -and [IO.File]::Exists($restore)) { [IO.File]::Delete($restore) }
          }
        }
        else { [IO.File]::Delete($settingsPath) }
      } elseif ($before.exists) { Write-Warning "Concurrent settings edit detected; the original backup was preserved at $backup." }
    }
    if ($ownBackup -and ($validated -or -not $replaced)) { [IO.File]::Delete($backup) }
    if ($ownTemp -and [IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
  }
  if ($Uninstall) { Write-Output 'OpenClaude notifier hooks removed.' }
  else { Write-Output 'OpenClaude notifier hooks installed. Other hook groups and overlays were not changed.' }
} finally { $lock.Dispose() }
