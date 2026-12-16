function Read-AuditModuleVersions {
    param([Parameter(Mandatory)][string[]] $Roots, [Parameter(Mandatory)][string] $Name)
    $versions = [System.Collections.Generic.HashSet[string]]::new()
    foreach ($root in $Roots) {
        if (-not (Test-Path -LiteralPath $root -ErrorAction Stop)) { continue }
        $rootItem = Get-Item -LiteralPath $root -Force -ErrorAction Stop
        if ($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse root is outside audit scope.' }
        $moduleRoot = Join-Path $root $Name
        if (-not (Test-Path -LiteralPath $moduleRoot -ErrorAction Stop)) { continue }
        $item = Get-Item -LiteralPath $moduleRoot -Force -ErrorAction Stop
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse module is outside audit scope.' }
        $directories = @(Get-ChildItem -LiteralPath $moduleRoot -Directory -Force -ErrorAction Stop | Select-Object -First 33)
        if ($directories.Count -gt 32) { throw 'Module directory limit exceeded.' }
        $candidates = @($moduleRoot) + @($directories | ForEach-Object {
            if ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse version is outside audit scope.' }
            $_.FullName
        })
        foreach ($directory in $candidates) {
            $manifest = Join-Path $directory "$Name.psd1"
            if (-not (Test-Path -LiteralPath $manifest -ErrorAction Stop)) { continue }
            $file = Get-Item -LiteralPath $manifest -Force -ErrorAction Stop
            if ($file.Length -gt 1MB -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw 'Manifest size or link outside audit scope.'
            }
            # Data-only parsing avoids importing dbatools or executing manifest expressions.
            $metadata = Import-PowerShellDataFile -LiteralPath $manifest -ErrorAction Stop
            $version = [string]$metadata.ModuleVersion
            if ($version -notmatch '^\d{1,6}(\.\d{1,6}){1,3}$') { throw 'Invalid module version metadata.' }
            $null = $versions.Add($version)
            if ($versions.Count -gt 32) { throw 'Version result limit exceeded.' }
        }
    }
    return @($versions | Sort-Object)
}

class AuditReason {
    [DscProperty()] [string] $Code
    [DscProperty()] [string] $Phrase
}

[DscResource()]
class DbatoolsPresence {
    [DscProperty(Key)] [string] $Name
    [DscProperty()] [string] $ApprovedVersions = ''
    [DscProperty(NotConfigurable)] [AuditReason[]] $Reasons

    [DbatoolsPresence] Get() {
        if ($this.Name -ne 'DbatoolsPresence') { throw 'Unsupported resource key.' }
        $approved = @()
        if ($this.ApprovedVersions) {
            $approved = @($this.ApprovedVersions.Split(','))
            if ($approved.Count -gt 32 -or @($approved | Where-Object {
                $_ -notmatch '^\d{1,6}(\.\d{1,6}){1,3}$'
            }).Count -or @($approved | Select-Object -Unique).Count -ne $approved.Count) {
                throw 'Invalid approved-version list.'
            }
        }
        $complete = $true
        $versions = @()
        $dependencies = @()
        $architecture = [System.Runtime.InteropServices.RuntimeInformation]::ProcessArchitecture.ToString().ToLowerInvariant()
        if (-not $global:IsWindows -or $architecture -ne 'x64') { throw 'Only Windows x64 audit scope is supported.' }
        $roots = @((Join-Path $env:ProgramFiles 'WindowsPowerShell\Modules'),
                   (Join-Path $env:ProgramFiles 'PowerShell\Modules'))
        try {
            $versions = @(Read-AuditModuleVersions -Roots $roots -Name 'dbatools')
            $dependencies = @(Read-AuditModuleVersions -Roots $roots -Name 'dbatools.library')
        } catch {
            # A bounded/read/parse failure is explicit incomplete evidence, never module absence.
            $complete = $false
        }
        $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
        $account = 'other'
        try { $account = if ($identity.IsSystem) { 'LocalSystem' } else { 'other' } }
        finally { $identity.Dispose() }
        $payload = @{
            schemaVersion = '1'; packageVersion = '1.0.0'
            roots = @('ProgramFiles-WindowsPowerShell', 'ProgramFiles-PowerShell')
            runtimeVersion = $global:PSVersionTable.PSVersion.ToString(); architecture = $architecture
            account = $account; complete = $complete
            versions = @($versions); approvedVersions = @($approved); dependencyVersions = @($dependencies)
        }
        $reason = [AuditReason]::new()
        $reason.Code = 'DbatoolsPresence:DbatoolsPresence:ObservationV1'
        $reason.Phrase = ConvertTo-Json -InputObject $payload -Depth 4 -Compress
        $result = [DbatoolsPresence]::new()
        $result.Name = $this.Name
        $result.ApprovedVersions = $this.ApprovedVersions
        $result.Reasons = @($reason)
        return $result
    }

    [bool] Test() {
        $result = $this.Get()
        $payload = ConvertFrom-Json -InputObject $result.Reasons[0].Phrase
        if (-not $payload.complete -or -not $payload.versions.Count -or -not $payload.dependencyVersions.Count) {
            return $false
        }
        if ($payload.approvedVersions.Count -and -not @($payload.versions | Where-Object {
            $_ -in $payload.approvedVersions
        }).Count) { return $false }
        return $true
    }

    [void] Set() {
        throw 'Audit-only resource: mutation is prohibited.'
    }
}
