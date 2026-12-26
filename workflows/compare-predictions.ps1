#Requires -Version 5.1
# One environment, one deterministic numeric prediction per observation.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][object[]]$Samples,
    [Parameter(Mandatory)][scriptblock]$Predict
)

$ErrorActionPreference = 'Stop'
if (!$Samples.Count) { throw 'No observations supplied' }
$index = 0
$rows = foreach ($sample in $Samples) {
    $index++
    if ([string]::IsNullOrWhiteSpace($sample.Observed)) {
        throw "Missing observation at sample $index"
    }
    $values = @(& $Predict $sample)
    if ($values.Count -ne 1 -or [string]::IsNullOrWhiteSpace($values[0])) {
        throw "Expected one prediction at sample $index"
    }
    $actual = [decimal]$sample.Observed
    $expected = [decimal]$values[0]
    [pscustomobject]@{
        Sample = $sample
        Predicted = $expected
        Observed = $actual
        Match = ($expected -eq $actual)
    }
}
$conflicts = @($rows | Where-Object { !$_.Match })
[pscustomobject]@{
    Checked = $index
    Consistent = ($conflicts.Count -eq 0)
    Conflicts = $conflicts
    Rows = @($rows)
}
