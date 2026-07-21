<#
  Ephemeral OCR run on Hetzner Cloud.
  Creates a box -> uploads code+data -> runs `prod.run --all` (fresh OCR, no cache)
  -> pulls the result CSVs back -> ALWAYS DELETES THE BOX (even on error/Ctrl+C).

  Runs on YOUR Windows machine. The Hetzner API token stays here, never on the
  box. The box is deleted in a finally{} so it cannot be left billing.

  PREREQUISITES (one-time):
    1. hcloud CLI on PATH (hcloud version works).
    2. Hetzner console -> Security -> API Tokens -> a READ/WRITE token.
    3. Your SSH public key uploaded in Hetzner -> Security -> SSH Keys (note its
       name); matching private key present locally.
    4. Locally: this repo, the BabyDataset folders, and db.csv.

  RUN:
    $env:HCLOUD_TOKEN = "<token>"
    ./ephemeral_ocr.ps1 -SshKeyName "dn-ocr" -Limit 5 -AppDir "...\my-python-app" -DataDir "...\Mock Run for Benchmarking" -DbCsv "...\file.csv"
#>
param(
  [Parameter(Mandatory = $true)][string]$SshKeyName,
  [Parameter(Mandatory = $true)][string]$AppDir,     # ...\my-python-app
  [Parameter(Mandatory = $true)][string]$DataDir,    # holds the BabyDataset * folders
  [Parameter(Mandatory = $true)][string]$DbCsv,      # master-sheet export csv
  [string]$ServerName = "dn-ocr-ephemeral",
  [string]$ServerType = "ccx23",                     # 4 dedicated vCPU / 16 GB
  [string]$Image      = "ubuntu-24.04",
  [string]$Location   = "nbg1",                       # Nuremberg (EU)
  [string]$SshKeyPath = "$env:USERPROFILE\.ssh\id_ed25519",
  [int]   $TimeoutSec = 600,
  [int]   $Limit      = 0,                             # 0 = all files; e.g. 5 = quick subset/type
  [int]   $OcrWorkers = 0,                             # 0 = auto (RAM-based); 1 = serial (safest, no OOM)
  [switch]$KeepBox                                    # debug: skip the auto-delete
)

$ErrorActionPreference = "Stop"
if (-not $env:HCLOUD_TOKEN) { throw "Set `$env:HCLOUD_TOKEN first (Hetzner read/write API token)." }

# Throwaway known_hosts so a reused IP with a new host key never prompts or
# mismatches. StrictHostKeyChecking=no => no interactive 'yes', no failure on a
# changed key (fine: we just created this box and will destroy it).
$KnownHosts = Join-Path $env:TEMP ("dn_known_hosts_" + [guid]::NewGuid().ToString("N"))
$SshArgs = @("-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=$KnownHosts",
             "-o", "ConnectTimeout=15", "-i", $SshKeyPath)

function Test-Port($ip, $port, $timeoutMs = 4000) {
  $c = New-Object System.Net.Sockets.TcpClient
  try {
    $iar = $c.BeginConnect($ip, $port, $null, $null)
    if ($iar.AsyncWaitHandle.WaitOne($timeoutMs, $false) -and $c.Connected) { $c.EndConnect($iar); return $true }
    return $false
  } catch { return $false } finally { $c.Close() }
}

# Wait until ssh can actually RUN A COMMAND (auth ready), not just until the port
# is open. A fresh Hetzner box opens 22 before cloud-init injects the key, so a
# too-early connection gets "Connection closed". EAP is relaxed during the probe
# so ssh's stderr can't become a terminating error (the PS 5.1 trap).
function Wait-SshReady($ip) {
  Write-Host "Waiting for SSH auth on $ip ..." -ForegroundColor Cyan
  for ($i = 0; $i -lt 60; $i++) {
    if (Test-Port $ip 22) {
      $prev = $ErrorActionPreference; $ErrorActionPreference = "SilentlyContinue"
      $out = ssh $SshArgs -o BatchMode=yes "root@$ip" "echo READY" 2>$null
      $code = $LASTEXITCODE
      $ErrorActionPreference = $prev
      if ($code -eq 0 -and $out -match "READY") { Write-Host "SSH ready." -ForegroundColor Green; return }
    }
    Start-Sleep 5
  }
  throw "SSH auth never became ready on $ip after ~5 min."
}

$created = $false
try {
  Write-Host "Creating $ServerType ($Image) in $Location ..." -ForegroundColor Green
  hcloud server create --name $ServerName --type $ServerType --image $Image --location $Location --ssh-key $SshKeyName | Out-Null
  $created = $true
  $ip = (hcloud server ip $ServerName).Trim()
  Write-Host "Server up at $ip" -ForegroundColor Green
  Wait-SshReady $ip
  $R = "root@$ip"

  Write-Host "Installing deps ..." -ForegroundColor Cyan
  # Ubuntu 24.04 ships Python 3.12; the project is pinned to 3.11 (paddle is
  # verified there), so pull 3.11 from the deadsnakes PPA.
  ssh $SshArgs $R @'
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq software-properties-common poppler-utils libgl1 libglib2.0-0 libgomp1 >/dev/null
add-apt-repository -y ppa:deadsnakes/ppa >/dev/null
apt-get update -qq
apt-get install -y -qq python3.11 python3.11-venv >/dev/null
mkdir -p /opt/dn/app/my-python-app /opt/dn/data
python3.11 -m venv /opt/dn/venv
/opt/dn/venv/bin/pip install -q --upgrade pip
echo "DEPS_OK"
'@
  if ($LASTEXITCODE -ne 0) { throw "Remote dependency install failed (exit $LASTEXITCODE)." }

  Write-Host "Uploading code + data (the slow part) ..." -ForegroundColor Cyan
  scp $SshArgs -r "$AppDir\prod" "$R`:/opt/dn/app/my-python-app/prod"
  if ($LASTEXITCODE -ne 0) { throw "Upload of prod/ failed." }
  scp $SshArgs "$AppDir\requirements-prod.txt" "$R`:/opt/dn/app/my-python-app/"
  scp $SshArgs "$DbCsv" "$R`:/opt/dn/data/db.csv"
  foreach ($t in @("BabyDataset POD", "BabyDataset PI", "BabyDataset PO")) {
    scp $SshArgs -r "$DataDir\$t" "$R`:/opt/dn/data/"
    if ($LASTEXITCODE -ne 0) { throw "Upload of '$t' failed." }
  }

  Write-Host "Installing prod requirements (paddle, etc.) ..." -ForegroundColor Cyan
  ssh $SshArgs $R "/opt/dn/venv/bin/pip install -q -r /opt/dn/app/my-python-app/requirements-prod.txt && echo PIP_OK"
  if ($LASTEXITCODE -ne 0) { throw "pip install of requirements-prod.txt failed on the box." }

  # Pre-download PaddleOCR models ONCE (det+rec+cls) so the concurrent workers
  # hit a warm /root/.paddleocr cache instead of racing to download the same
  # .tar files at once (corruption / 'unexpected end of data' / OOM on cold start).
  Write-Host "Warming up PaddleOCR models (one-time download) ..." -ForegroundColor Cyan
  ssh $SshArgs $R "cd /opt/dn/app/my-python-app && /opt/dn/venv/bin/python -m prod.warmup"
  if ($LASTEXITCODE -ne 0) { throw "PaddleOCR model warm-up failed." }

  $limitArg = if ($Limit -gt 0) { "--limit $Limit" } else { "" }
  $workersArg = if ($OcrWorkers -gt 0) { "--ocr-workers $OcrWorkers" } else { "" }
  Write-Host "Running OCR on all three types (FRESH, no cache) $limitArg $workersArg ..." -ForegroundColor Green
  ssh $SshArgs $R @"
cd /opt/dn/app/my-python-app
rm -f prod_cache.json
export DN_PROJECT_ROOT=/opt/dn/data DN_DB_CSV=/opt/dn/data/db.csv DN_TESSERACT_CMD=tesseract
/opt/dn/venv/bin/python -m prod.run --all --no-review --timeout $TimeoutSec $limitArg $workersArg
"@

  Write-Host "Pulling results back ..." -ForegroundColor Cyan
  $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
  $dest = Join-Path $AppDir "hetzner_results_$stamp"
  New-Item -ItemType Directory -Force -Path $dest | Out-Null
  scp $SshArgs "$R`:/opt/dn/app/my-python-app/prod_results_*.csv" "$dest"
  scp $SshArgs "$R`:/opt/dn/app/my-python-app/prod_results_*.manifest.json" "$dest"
  Write-Host "Results saved to $dest" -ForegroundColor Green
}
finally {
  if ($created -and -not $KeepBox) {
    Write-Host "Destroying $ServerName (ephemeral teardown) ..." -ForegroundColor Yellow
    hcloud server delete $ServerName | Out-Null
    Write-Host "Box deleted. Billing stopped." -ForegroundColor Yellow
  }
  elseif ($KeepBox) {
    Write-Host "KeepBox set - server LEFT RUNNING (still billing). Delete with: hcloud server delete $ServerName" -ForegroundColor Red
  }
  if (Test-Path $KnownHosts) { Remove-Item $KnownHosts -Force -ErrorAction SilentlyContinue }
}
