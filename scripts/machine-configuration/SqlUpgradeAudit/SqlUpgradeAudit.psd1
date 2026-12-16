@{
    RootModule = 'SqlUpgradeAudit.psm1'
    ModuleVersion = '1.0.0'
    GUID = 'be519b62-d1b5-463a-9c2c-bd83ea57e14c'
    PowerShellVersion = '7.1'
    DscResourcesToExport = @('DbatoolsPresence')
    # A wildcard forces module analysis to discover DSC classes as well as this helper.
    FunctionsToExport = @('Read-AuditModuleVersion*')
    CmdletsToExport = @()
    VariablesToExport = @()
    AliasesToExport = @()
}
