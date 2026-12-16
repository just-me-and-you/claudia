# 在 Windows 桌面创建新版 Claudia (Apple UI) 独立快捷方式（附带每日轮换猫头鹰图标）
$ErrorActionPreference = 'Stop'
$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$desktop = [Environment]::GetFolderPath('Desktop')
$shell = New-Object -ComObject WScript.Shell

$ordinal = [int]((Get-Date).Date - [datetime]'0001-01-01').Days + 1
$iconName = if (($ordinal % 2) -eq 0) { 'owl_book.ico' } else { 'owl_laptop.ico' }
$iconPath = Join-Path $projectDir ("icons\" + $iconName)

$lnkPath = Join-Path $desktop 'Claudia.lnk'
$sc = $shell.CreateShortcut($lnkPath)
$sc.TargetPath = Join-Path $projectDir '启动Claudia.bat'
$sc.WorkingDirectory = $projectDir
$sc.Description = 'Claudia (Apple HIG / Liquid Glass 版) - Claude 中英自动双语伴侣'
if (Test-Path $iconPath) {
    $sc.IconLocation = ($iconPath + ',0')
}
$sc.Save()
Write-Host "[✓] 已创建桌面快捷方式: $lnkPath (今日图标: $iconName)"
