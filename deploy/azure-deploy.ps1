# Triển khai Chứng từ số lên Azure (Container Apps + Azure SQL + Blob + Service Bus + Key Vault).
#
# Yêu cầu trên máy chạy script:
#   - Azure CLI (az) đã đăng nhập:  az login
#   - Tài khoản có quyền Owner (hoặc Contributor + User Access Administrator) trên subscription
#   - Tùy chọn: go-sqlcmd (winget install sqlcmd) để tự cấp quyền SQL cho managed identity
#
# Ví dụ:
#   .\deploy\azure-deploy.ps1 -SubscriptionId <id> -ResourceGroup rg-chungtu -AdminEmails "admin@congty.vn"
#
# Chạy lại script an toàn: tài nguyên đã có sẽ được giữ, Container App được cập nhật image mới.
param(
  [Parameter(Mandatory = $true)][string]$SubscriptionId,
  [Parameter(Mandatory = $true)][string]$ResourceGroup,
  [Parameter(Mandatory = $true)][string]$AdminEmails,
  [string]$Location = "southeastasia",
  # Tiền tố tên tài nguyên: chữ thường và số, 3-12 ký tự; mặc định sinh từ subscription + RG
  [string]$Prefix = "",
  [ValidateSet("password", "entra")][string]$AuthMode = "password",
  # Chỉ cần khi AuthMode = entra (App registration single-tenant)
  [string]$EntraClientId = "",
  [SecureString]$EntraClientSecret,
  # Gửi email (thông báo chứng từ, quên mật khẩu). Cần Azure Communication Services Email đã tạo
  # sẵn (xem docs/DEPLOY.md, mục "Gửi email"). Bỏ trống: hệ thống chạy không gửi email.
  [string]$MailSender = "",
  [SecureString]$AcsEmailConnectionString,
  # Địa chỉ công khai dùng trong liên kết email; bỏ trống thì suy ra từ Container Apps Environment
  [string]$PublicBaseUrl = "",
  # Bật Microsoft Defender for Storage (quét mã độc khi tải lên) và chặn xem/tải tệp chưa quét sạch.
  # Có phí theo dung lượng quét (xem docs/DEPLOY.md, mục "Quét virus tệp tải lên").
  [switch]$MalwareScan,
  # Build image bằng Docker trên máy rồi đẩy lên ACR, thay cho "az acr build".
  # Cần khi subscription bị chặn ACR Tasks (thường gặp ở Azure for Students: TasksOperationsNotAllowed).
  [switch]$LocalBuild,
  [string]$ImageTag = (Get-Date -Format "yyyyMMddHHmmss")
)
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

function Invoke-Az {
  # az là lệnh ngoài: PowerShell không tự dừng khi lỗi nên phải kiểm tra mã thoát.
  # Windows PowerShell 5.1 coi mỗi dòng stderr (kể cả WARNING) là lỗi dừng khi "Stop", nên hạ xuống trong hàm.
  $ErrorActionPreference = "Continue"
  $output = & az @args
  if ($LASTEXITCODE -ne 0) { throw "Lệnh thất bại: az $($args -join ' ')" }
  return $output
}

function Test-Az {
  $ErrorActionPreference = "Continue"
  & az @args 2>$null | Out-Null
  return $LASTEXITCODE -eq 0
}

function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

if ($AuthMode -eq "entra" -and (-not $EntraClientId -or -not $EntraClientSecret)) {
  throw "AuthMode=entra cần -EntraClientId và -EntraClientSecret."
}

if (([bool]$MailSender) -ne ([bool]$AcsEmailConnectionString)) {
  throw "Gửi email cần cả -MailSender và -AcsEmailConnectionString (hoặc bỏ cả hai)."
}
$MailEnabled = [bool]$MailSender

# ------------------------------------------------------------------ chuẩn bị
Step "Chọn subscription và cài extension"
Invoke-Az account set --subscription $SubscriptionId | Out-Null
Invoke-Az extension add --name containerapp --upgrade --only-show-errors | Out-Null
foreach ($ns in "Microsoft.App", "Microsoft.OperationalInsights", "Microsoft.ContainerRegistry",
                "Microsoft.Sql", "Microsoft.Storage", "Microsoft.ServiceBus", "Microsoft.KeyVault",
                "Microsoft.ManagedIdentity") {
  Invoke-Az provider register --namespace $ns --wait | Out-Null
}
$TenantId = Invoke-Az account show --query tenantId -o tsv
$Me = Invoke-Az ad signed-in-user show --query "{id:id, upn:userPrincipalName}" -o json | ConvertFrom-Json

if (-not $Prefix) {
  $hash = [System.BitConverter]::ToString(
    [System.Security.Cryptography.SHA256]::Create().ComputeHash(
      [System.Text.Encoding]::UTF8.GetBytes("$SubscriptionId/$ResourceGroup"))).Replace("-", "").ToLower()
  $Prefix = "chungtu" + $hash.Substring(0, 5)
}
$Names = @{
  Acr        = "${Prefix}acr"
  Identity   = "$Prefix-id"
  Storage    = "${Prefix}st"
  ServiceBus = "$Prefix-bus"  # Azure cấm tên namespace kết thúc bằng "-sb"
  Queue      = "chungtu-events"
  SqlServer  = "$Prefix-sql"
  SqlDb      = "chungtu"
  KeyVault   = "$Prefix-kv"
  Env        = "$Prefix-env"
  Web        = "$Prefix-web"
  Worker     = "$Prefix-worker"
}
Write-Host "Tiền tố tài nguyên: $Prefix"

Step "Resource Group"
Invoke-Az group create --name $ResourceGroup --location $Location -o none

# ------------------------------------------------------------------ danh tính
Step "Managed identity dùng chung cho web và worker"
Invoke-Az identity create --name $Names.Identity --resource-group $ResourceGroup --location $Location -o none
$Identity = Invoke-Az identity show --name $Names.Identity --resource-group $ResourceGroup `
  --query "{id:id, clientId:clientId, principalId:principalId}" -o json | ConvertFrom-Json

function Grant-Role($role, $scope, $principalId, $type = "ServicePrincipal") {
  # Không dùng "length(@)": az trên Windows là az.cmd, cmd.exe hiểu sai dấu ngoặc trong tham số
  $ids = @(Invoke-Az role assignment list --assignee $principalId --role $role --scope $scope --query "[].id" -o tsv)
  if (-not ($ids -join "")) {
    Invoke-Az role assignment create --assignee-object-id $principalId --assignee-principal-type $type `
      --role $role --scope $scope -o none
  }
}

# ------------------------------------------------------------------ registry + image
Step "Azure Container Registry và build image (build trên Azure, không cần Docker máy local)"
if (-not (Test-Az acr show --name $Names.Acr --resource-group $ResourceGroup)) {
  Invoke-Az acr create --name $Names.Acr --resource-group $ResourceGroup --location $Location --sku Basic `
    --admin-enabled false -o none
}
$AcrId = Invoke-Az acr show --name $Names.Acr --query id -o tsv
$AcrServer = Invoke-Az acr show --name $Names.Acr --query loginServer -o tsv
Grant-Role "AcrPull" $AcrId $Identity.principalId
$Image = "$AcrServer/chungtu:$ImageTag"
if ($LocalBuild) {
  Invoke-Az acr login --name $Names.Acr | Out-Null
  # docker ghi tiến độ ra stderr: không để Windows PowerShell 5.1 coi đó là lỗi dừng
  & { $ErrorActionPreference = "Continue"
      & docker build --platform linux/amd64 -t $Image -f "$RepoRoot/Dockerfile" $RepoRoot
      if ($LASTEXITCODE -eq 0) { & docker push $Image } }
  if ($LASTEXITCODE -ne 0) { throw "Build hoặc đẩy image bằng Docker thất bại (Docker Desktop đã chạy chưa?)" }
} else {
  Invoke-Az acr build --registry $Names.Acr --image "chungtu:$ImageTag" --file "$RepoRoot/Dockerfile" $RepoRoot -o none
}

# ------------------------------------------------------------------ storage
Step "Storage Account và container riêng tư"
if (-not (Test-Az storage account show --name $Names.Storage --resource-group $ResourceGroup)) {
  Invoke-Az storage account create --name $Names.Storage --resource-group $ResourceGroup --location $Location `
    --sku Standard_ZRS --kind StorageV2 --https-only true --min-tls-version TLS1_2 `
    --allow-blob-public-access false --allow-shared-key-access false -o none
}
$StorageId = Invoke-Az storage account show --name $Names.Storage --resource-group $ResourceGroup --query id -o tsv
Invoke-Az storage account blob-service-properties update --account-name $Names.Storage --resource-group $ResourceGroup `
  --enable-delete-retention true --delete-retention-days 30 --enable-versioning true -o none
Grant-Role "Storage Blob Data Contributor" $StorageId $Identity.principalId
# Người chạy script cần quyền dữ liệu để tạo container (shared key đã tắt)
Grant-Role "Storage Blob Data Contributor" $StorageId $Me.id "User"
Start-Sleep -Seconds 30
Invoke-Az storage container create --name documents --account-name $Names.Storage --auth-mode login `
  --public-access off -o none

if ($MalwareScan) {
  Step "Bật Defender for Storage (quét mã độc khi tải lên, tối đa 50 GB mỗi tháng)"
  # Vượt hạn mức thì tệp mới không được quét và bị ứng dụng chặn; tăng capGBPerMonth nếu cần
  $DefenderBody = Join-Path ([System.IO.Path]::GetTempPath()) "defender-storage.json"
  '{"properties":{"isEnabled":true,"malwareScanning":{"onUpload":{"isEnabled":true,"capGBPerMonth":50}},"sensitiveDataDiscovery":{"isEnabled":false},"overrideSubscriptionLevelSettings":true}}' |
    Set-Content -Path $DefenderBody -Encoding ascii
  Invoke-Az rest --method put --body "@$DefenderBody" -o none `
    --url "https://management.azure.com$StorageId/providers/Microsoft.Security/defenderForStorageSettings/current?api-version=2022-12-01-preview"
  Remove-Item $DefenderBody -ErrorAction SilentlyContinue
  # Đọc index tag chứa kết quả quét cần quyền blobs/tags/read (Blob Data Contributor không có)
  Grant-Role "Storage Blob Data Owner" $StorageId $Identity.principalId
}

# ------------------------------------------------------------------ service bus
Step "Service Bus namespace và queue"
if (-not (Test-Az servicebus namespace show --name $Names.ServiceBus --resource-group $ResourceGroup)) {
  Invoke-Az servicebus namespace create --name $Names.ServiceBus --resource-group $ResourceGroup `
    --location $Location --sku Basic --disable-local-auth true -o none
}
if (-not (Test-Az servicebus queue show --name $Names.Queue --namespace-name $Names.ServiceBus --resource-group $ResourceGroup)) {
  Invoke-Az servicebus queue create --name $Names.Queue --namespace-name $Names.ServiceBus `
    --resource-group $ResourceGroup --max-delivery-count 10 -o none
}
$SbId = Invoke-Az servicebus namespace show --name $Names.ServiceBus --resource-group $ResourceGroup --query id -o tsv
Grant-Role "Azure Service Bus Data Sender" $SbId $Identity.principalId
Grant-Role "Azure Service Bus Data Receiver" $SbId $Identity.principalId

# ------------------------------------------------------------------ azure sql
Step "Azure SQL (chỉ xác thực Microsoft Entra, không mật khẩu SQL)"
if (-not (Test-Az sql server show --name $Names.SqlServer --resource-group $ResourceGroup)) {
  Invoke-Az sql server create --name $Names.SqlServer --resource-group $ResourceGroup --location $Location `
    --enable-ad-only-auth --external-admin-principal-type User `
    --external-admin-name $Me.upn --external-admin-sid $Me.id --minimal-tls-version 1.2 -o none
}
# Cho phép dịch vụ Azure (Container Apps) kết nối; truy cập vẫn cần token Entra hợp lệ
Invoke-Az sql server firewall-rule create --server $Names.SqlServer --resource-group $ResourceGroup `
  --name AllowAzureServices --start-ip-address 0.0.0.0 --end-ip-address 0.0.0.0 -o none
if (-not (Test-Az sql db show --name $Names.SqlDb --server $Names.SqlServer --resource-group $ResourceGroup)) {
  Invoke-Az sql db create --name $Names.SqlDb --server $Names.SqlServer --resource-group $ResourceGroup `
    --edition GeneralPurpose --compute-model Serverless --family Gen5 --capacity 1 `
    --auto-pause-delay 60 --backup-storage-redundancy Local -o none
}
$SqlHost = "$($Names.SqlServer).database.windows.net"
$Odbc = "Driver={ODBC Driver 18 for SQL Server};Server=tcp:$SqlHost,1433;Database=$($Names.SqlDb);" +
        "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=30;" +
        "Authentication=ActiveDirectoryMsi;UID=$($Identity.clientId)"
$SqlUrl = "mssql+pyodbc:///?odbc_connect=" + [uri]::EscapeDataString($Odbc)

$GrantSql = @"
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'$($Names.Identity)')
  CREATE USER [$($Names.Identity)] FROM EXTERNAL PROVIDER;
ALTER ROLE db_datareader ADD MEMBER [$($Names.Identity)];
ALTER ROLE db_datawriter ADD MEMBER [$($Names.Identity)];
ALTER ROLE db_ddladmin ADD MEMBER [$($Names.Identity)];
"@
$SqlGranted = $false
if (Get-Command sqlcmd -ErrorAction SilentlyContinue) {
  $myIp = (Invoke-RestMethod -Uri "https://api.ipify.org")
  Invoke-Az sql server firewall-rule create --server $Names.SqlServer --resource-group $ResourceGroup `
    --name DeployClient --start-ip-address $myIp --end-ip-address $myIp -o none
  # Lỗi sqlcmd không được dừng script: khi đó in T-SQL để chạy tay (xem cuối script)
  & { $ErrorActionPreference = "Continue"; & sqlcmd -S $SqlHost -d $Names.SqlDb --authentication-method ActiveDirectoryDefault -Q $GrantSql }
  if ($LASTEXITCODE -eq 0) { $SqlGranted = $true }
  Invoke-Az sql server firewall-rule delete --server $Names.SqlServer --resource-group $ResourceGroup `
    --name DeployClient -o none
}

# ------------------------------------------------------------------ key vault
Step "Key Vault và secret"
if (-not (Test-Az keyvault show --name $Names.KeyVault --resource-group $ResourceGroup)) {
  Invoke-Az keyvault create --name $Names.KeyVault --resource-group $ResourceGroup --location $Location `
    --enable-rbac-authorization true --retention-days 30 -o none
}
$KvId = Invoke-Az keyvault show --name $Names.KeyVault --query id -o tsv
$KvUri = Invoke-Az keyvault show --name $Names.KeyVault --query properties.vaultUri -o tsv
Grant-Role "Key Vault Secrets Officer" $KvId $Me.id "User"
Grant-Role "Key Vault Secrets User" $KvId $Identity.principalId
Start-Sleep -Seconds 30  # chờ phân quyền có hiệu lực

if (-not (Test-Az keyvault secret show --vault-name $Names.KeyVault --name secret-key)) {
  $bytes = New-Object byte[] 48
  [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  $secretKey = [Convert]::ToBase64String($bytes)
  Invoke-Az keyvault secret set --vault-name $Names.KeyVault --name secret-key --value $secretKey -o none
}
$Secrets = @("secret-key=keyvaultref:${KvUri}secrets/secret-key,identityref:$($Identity.id)")
if ($AuthMode -eq "password") {
  # Mã khởi tạo quản trị: chỉ người có quyền đọc Key Vault (người triển khai) mới có mã này,
  # nên không ai chiếm được tài khoản quản trị đầu tiên chỉ bằng cách đăng ký trước.
  if (-not (Test-Az keyvault secret show --vault-name $Names.KeyVault --name admin-bootstrap-code)) {
    $codeBytes = New-Object byte[] 24
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($codeBytes)
    $bootstrapCode = [BitConverter]::ToString($codeBytes).Replace("-", "").ToLower()
    Invoke-Az keyvault secret set --vault-name $Names.KeyVault --name admin-bootstrap-code --value $bootstrapCode -o none
  }
  $Secrets += "admin-bootstrap-code=keyvaultref:${KvUri}secrets/admin-bootstrap-code,identityref:$($Identity.id)"
}
if ($AuthMode -eq "entra") {
  $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [Runtime.InteropServices.Marshal]::SecureStringToBSTR($EntraClientSecret))
  Invoke-Az keyvault secret set --vault-name $Names.KeyVault --name entra-client-secret --value $plain -o none
  $Secrets += "entra-client-secret=keyvaultref:${KvUri}secrets/entra-client-secret,identityref:$($Identity.id)"
}
if ($MailEnabled) {
  $acsPlain = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [Runtime.InteropServices.Marshal]::SecureStringToBSTR($AcsEmailConnectionString))
  Invoke-Az keyvault secret set --vault-name $Names.KeyVault --name acs-email-connection-string --value $acsPlain -o none
  $Secrets += "acs-email-connection-string=keyvaultref:${KvUri}secrets/acs-email-connection-string,identityref:$($Identity.id)"
}

# ------------------------------------------------------------------ container apps
Step "Container Apps Environment (kèm Log Analytics)"
if (-not (Test-Az containerapp env show --name $Names.Env --resource-group $ResourceGroup)) {
  # Ghi rõ chế độ: Azure CLI mới mặc định tạo môi trường Express, loại này không nhận secret tham chiếu Key Vault
  Invoke-Az containerapp env create --name $Names.Env --resource-group $ResourceGroup --location $Location `
    --environment-mode WorkloadProfiles -o none
}

$EnvVars = @(
  "BACKEND=azure",
  "AUTH_MODE=$AuthMode",
  "ADMIN_EMAILS=$AdminEmails",
  "SECRET_KEY=secretref:secret-key",
  "AZURE_MANAGED_IDENTITY_CLIENT_ID=$($Identity.clientId)",
  "AZURE_SQL_URL=$SqlUrl",
  "AZURE_STORAGE_ACCOUNT_URL=https://$($Names.Storage).blob.core.windows.net",
  "AZURE_STORAGE_CONTAINER=documents",
  "AZURE_SERVICEBUS_NAMESPACE=$($Names.ServiceBus)",
  "AZURE_SERVICEBUS_QUEUE=$($Names.Queue)"
)
if ($MalwareScan) { $EnvVars += "MALWARE_SCAN=1" }
if ($AuthMode -eq "password") {
  $EnvVars += "ADMIN_BOOTSTRAP_CODE=secretref:admin-bootstrap-code"
}
if ($MailEnabled) {
  if (-not $PublicBaseUrl) {
    # Địa chỉ app ngoài có dạng <tên app>.<defaultDomain của environment>; biết trước khi tạo app
    $DefaultDomain = Invoke-Az containerapp env show --name $Names.Env --resource-group $ResourceGroup `
      --query properties.defaultDomain -o tsv
    $PublicBaseUrl = "https://$($Names.Web).$DefaultDomain"
  }
  $EnvVars += "MAIL_BACKEND=acs", "MAIL_SENDER=$MailSender", "PUBLIC_BASE_URL=$PublicBaseUrl",
              "ACS_EMAIL_CONNECTION_STRING=secretref:acs-email-connection-string"
}
if ($AuthMode -eq "entra") {
  $EnvVars += "AZURE_TENANT_ID=$TenantId", "AZURE_CLIENT_ID=$EntraClientId",
              "AZURE_CLIENT_SECRET=secretref:entra-client-secret"
}

function Deploy-App($name, [string[]]$extraCreateArgs, [string[]]$command) {
  $vars = $EnvVars
  if ($name -eq $Names.Web -and $AuthMode -eq "entra") {
    $fqdnNow = & az containerapp show --name $name --resource-group $ResourceGroup `
      --query properties.configuration.ingress.fqdn -o tsv 2>$null
    if ($fqdnNow) { $vars += "AZURE_REDIRECT_URI=https://$fqdnNow/auth/callback" }
  }
  if (Test-Az containerapp show --name $name --resource-group $ResourceGroup) {
    Invoke-Az containerapp secret set --name $name --resource-group $ResourceGroup --secrets @Secrets -o none
    $updateArgs = @("containerapp", "update", "--name", $name, "--resource-group", $ResourceGroup,
                    "--image", $Image, "--set-env-vars") + $vars + @("-o", "none")
    if ($command) { $updateArgs += @("--command") + $command }
    Invoke-Az @updateArgs
  } else {
    $createArgs = @("containerapp", "create", "--name", $name, "--resource-group", $ResourceGroup,
                    "--environment", $Names.Env, "--image", $Image,
                    "--user-assigned", $Identity.id, "--registry-server", $AcrServer,
                    "--registry-identity", $Identity.id, "--cpu", "0.5", "--memory", "1.0Gi",
                    "--secrets") + $Secrets + @("--env-vars") + $vars + $extraCreateArgs + @("-o", "none")
    if ($command) { $createArgs += @("--command") + $command }
    Invoke-Az @createArgs
  }
}

Step "Web app"
Deploy-App $Names.Web @("--ingress", "external", "--target-port", "8080", "--transport", "auto",
                        "--min-replicas", "1", "--max-replicas", "3") $null
$Fqdn = Invoke-Az containerapp show --name $Names.Web --resource-group $ResourceGroup `
  --query properties.configuration.ingress.fqdn -o tsv
if ($AuthMode -eq "entra") {
  # Lần đầu chưa biết FQDN: cập nhật redirect URI sau khi app đã có địa chỉ
  Invoke-Az containerapp update --name $Names.Web --resource-group $ResourceGroup `
    --set-env-vars "AZURE_REDIRECT_URI=https://$Fqdn/auth/callback" -o none
}

Step "Worker Service Bus (không mở ingress)"
Deploy-App $Names.Worker @("--min-replicas", "1", "--max-replicas", "1") @("python", "worker.py")

# ------------------------------------------------------------------ kết quả
Write-Host "`nHoàn tất triển khai." -ForegroundColor Green
Write-Host "Địa chỉ ứng dụng: https://$Fqdn"
if (-not $SqlGranted) {
  Write-Host "`nBƯỚC BẮT BUỘC CÒN LẠI: cấp quyền Azure SQL cho managed identity." -ForegroundColor Yellow
  Write-Host "Azure Portal > SQL database '$($Names.SqlDb)' > Query editor (đăng nhập bằng $($Me.upn)), chạy:"
  Write-Host $GrantSql
  Write-Host "Sau đó khởi động lại: az containerapp revision restart (hoặc chạy lại script này)."
}
if ($MailEnabled) {
  Write-Host "`nEmail: gửi qua Azure Communication Services từ $MailSender; liên kết trong email dùng $PublicBaseUrl."
  Write-Host "Nếu địa chỉ trên khác với Địa chỉ ứng dụng ở trên, chạy lại script với -PublicBaseUrl <địa chỉ đúng>."
} else {
  Write-Host "`nEmail đang tắt (chưa truyền -MailSender và -AcsEmailConnectionString): không có thông báo email và không có chức năng quên mật khẩu."
}
if ($AuthMode -eq "password") {
  Write-Host "`nTạo tài khoản quản trị đầu tiên:" -ForegroundColor Yellow
  Write-Host "  1. Lấy mã khởi tạo (chỉ người có quyền đọc Key Vault xem được; không chia sẻ mã này):"
  Write-Host "     az keyvault secret show --vault-name $($Names.KeyVault) --name admin-bootstrap-code --query value -o tsv"
  Write-Host "  2. Mở https://$Fqdn/register, đăng ký bằng email quản trị ($AdminEmails) và nhập mã vào ô 'Mã khởi tạo quản trị'."
  Write-Host "Không có mã này thì không ai nhận được quyền quản trị, kể cả khi đăng ký trước bằng email quản trị."
} else {
  Write-Host "`nThêm Redirect URI vào App registration: https://$Fqdn/auth/callback"
}
