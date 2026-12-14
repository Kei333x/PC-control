param(
    [int]$IntervalSeconds = 30,
    [string]$OutFile = (Join-Path $PSScriptRoot ("data\porte_{0:yyyyMMdd_HHmm}.csv" -f (Get-Date)))
)

# Sola lettura: registra le porte dinamiche (>= 49152) per processo finché non si preme Ctrl+C.
# Righe "_TOTALE" = somma; righe "_RISERVATE" = porte bloccate da Hyper-V/WinNAT (excludedportrange).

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
"Scrivo su $OutFile ogni $IntervalSeconds s. Ctrl+C per fermare."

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
            $rows += [pscustomobject]@{Ora = $now; Proto = $set.P; Processo = $names[$g.Name]; Pid = $g.Name; Porte = $g.Count; TimeWait = $tw}
        }
        $rows += [pscustomobject]@{Ora = $now; Proto = $set.P; Processo = '_TOTALE'; Pid = ''; Porte = @($set.D).Count; TimeWait = ''}
        $rows += [pscustomobject]@{Ora = $now; Proto = $set.P; Processo = '_RISERVATE'; Pid = ''; Porte = (Get-ReservedCount $set.P.ToLower()); TimeWait = ''}
    }
    $rows | Export-Csv -Path $OutFile -Append -NoTypeInformation -Encoding UTF8
    "{0}  TCP {1}  UDP {2}" -f $now, @($tcp).Count, @($udp).Count
    Start-Sleep -Seconds $IntervalSeconds
}
