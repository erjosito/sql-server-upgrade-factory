Configuration SqlUpgradeDbatoolsAudit {
    param([string] $ApprovedVersions = '')
    Import-DscResource -ModuleName SqlUpgradeAudit -ModuleVersion '1.0.0'
    Node localhost {
        DbatoolsPresence DbatoolsPresence {
            Name = 'DbatoolsPresence'
            ApprovedVersions = $ApprovedVersions
        }
    }
}
