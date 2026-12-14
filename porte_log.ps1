param(
    [int]$IntervalSeconds = 30,
    [string]$OutFile = (Join-Path $PSScriptRoot ("data\porte_{0:yyyyMMdd_HHmm}.csv" -f (Get-Date)))
)

# Read-only: logs the dynamic ports (>= 49152) used by each process until you press Ctrl+C.
# "_TOTAL" rows = sum; "_RESERVED" rows = ports blocked by Hyper-V/WinNAT (excludedportrange).

function Get-ReservedCount([string]$proto) {
    $sum = 0
    foreach ($line in (netsh int ipv4 show excludedportrange $proto)) {
        if ($line -match '^\s*(\d+)\s+(\d+)') {
            $a = [int]$Matches[1]; $b = [int]$Matches[2]
            if ($b -ge 49152) { $sum += $b - [math]::Max($a, 49152) + 1 }
        }
    }
    $sum
}

New-Item -ItemType Directory -Force -Path (Split-Path $OutFile) | Out-Null
"Writing to $OutFile every $IntervalSeconds s. Press Ctrl+C to stop."

while ($true) {
    $now = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    $names = @{}
    Get-Process | ForEach-Object { $names[[string]$_.Id] = $_.Name }
    $tcp = Get-NetTCPConnection -ErrorAction SilentlyContinue | Where-Object LocalPort -ge 49152
    $udp = Get-NetUDPEndpoint -ErrorAction SilentlyContinue | Where-Object LocalPort -ge 49152
    $rows = @()
    foreach ($set in @(@{P = 'TCP'; D = $tcp}, @{P = 'UDP'; D = $udp})) {
        foreach ($g in ($set.D | Group-Object OwningProcess)) {
            $tw = if ($set.P -eq 'TCP') { @($g.Group | Where-Object State -eq 'TimeWait').Count } else { 0 }
            $rows += [pscustomobject]@{Time = $now; Proto = $set.P; Process = $names[$g.Name]; Pid = $g.Name; Ports = $g.Count; TimeWait = $tw}
        }
        $rows += [pscustomobject]@{Time = $now; Proto = $set.P; Process = '_TOTAL'; Pid = ''; Ports = @($set.D).Count; TimeWait = ''}
        $rows += [pscustomobject]@{Time = $now; Proto = $set.P; Process = '_RESERVED'; Pid = ''; Ports = (Get-ReservedCount $set.P.ToLower()); TimeWait = ''}
    }
    $rows | Export-Csv -Path $OutFile -Append -NoTypeInformation -Encoding UTF8
    "{0}  TCP {1}  UDP {2}" -f $now, @($tcp).Count, @($udp).Count
    Start-Sleep -Seconds $IntervalSeconds
}
