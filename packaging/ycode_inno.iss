; 星瑶Code 的 Inno Setup 安装脚本。
; 从 packaging 目录解析相对路径；编译前需要先生成 ..\dist\ycode 与向导位图。

#ifndef AppVersion
  #define AppVersion "1.4.10"
#endif
#ifndef VersionInfoVersion
  #define VersionInfoVersion "1.4.10.0"
#endif
#ifndef InstallMode
  #define InstallMode "full"
#endif
#ifndef OutputBaseFilename
  #if InstallMode == "cli"
    #define OutputBaseFilename "Y-code-cli-" + AppVersion
  #else
    #define OutputBaseFilename "XingYaoCode-" + AppVersion
  #endif
#endif

[Setup]
; 固定 AppId 用于升级识别；花括号在 Inno 指令中需要写成双花括号。
AppId={{F2C3B7A4-93B8-49E7-8F6F-9C5C5E9C143E}
#if InstallMode == "cli"
AppName=星瑶Code CLI
AppVerName=星瑶Code CLI {#AppVersion}
VersionInfoDescription=星瑶Code CLI Setup
VersionInfoProductName=星瑶Code CLI
UninstallDisplayName=星瑶Code CLI
#else
AppName=星瑶Code
AppVerName=星瑶Code {#AppVersion}
VersionInfoDescription=星瑶Code Setup
VersionInfoProductName=星瑶Code
UninstallDisplayName=星瑶Code
#endif
AppVersion={#AppVersion}
AppPublisher=星瑶
VersionInfoVersion={#VersionInfoVersion}
VersionInfoCompany=星瑶

; 默认用户级安装；用户可在对话框中切换为需要 UAC 的机器级安装。
; {autopf} 会按安装范围映射到 Program Files 或 %LOCALAPPDATA%\Programs。
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\Y-code
DefaultGroupName=星瑶Code

; 安装包输出与压缩设置（对齐星渊：lzma2/max 固实压缩 + 64 位架构）。
OutputDir=..\dist
OutputBaseFilename={#OutputBaseFilename}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

; 安装器、卸载入口及向导侧栏使用星瑶品牌资源（向导位图由 build_release.py 现场绘制）。
SetupIconFile=..\assets\ycode.ico
UninstallDisplayIcon={app}\Y-code.exe
WizardImageFile=wizard_banner.bmp
WizardSmallImageFile=wizard_small.bmp
WizardImageStretch=yes
LicenseFile=LICENSE_DISCLAIMER.txt

[Languages]
; 使用内置简体中文语言文件与英文默认界面，不依赖编译机编译器目录。
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

#if InstallMode != "cli"
[Tasks]
; 桌面入口和命令行入口相互独立，开始菜单入口始终安装。
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："
Name: "cli"; Description: "安装命令行版（ycode 命令）"; GroupDescription: "附加任务："
#endif

[Files]
; 注意：Inno Setup 配合 recursesubdirs 使用时，Excludes 条目必须加前导反斜杠 "\"
; 才能锚定到源根目录；裸写 "config.json" 会递归误杀所有子目录同名文件
; （例如 _internal\pets\xingyao_pet\src\renderer\config.json）。
#if InstallMode == "cli"
; CLI 独立安装模式：包含 ycode.exe 及共享运行库，仅排除根目录旧自写卸载器与配置文件。
Source: "..\dist\ycode\*"; DestDir: "{app}"; Excludes: "\Y-code-uninstall.exe,\config.json"; Flags: ignoreversion recursesubdirs createallsubdirs
#else
; GUI 及 onedir 运行库；命令行 EXE 由下面的独立条目按任务选择安装。
Source: "..\dist\ycode\*"; DestDir: "{app}"; Excludes: "\Y-code-uninstall.exe,\ycode.exe,\config.json"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\dist\ycode\ycode.exe"; DestDir: "{app}"; Flags: ignoreversion; Check: IsTaskSelected('cli')
#endif

[InstallDelete]
; 旧版自写卸载器不能混入 Inno 管理的安装目录。
Type: files; Name: "{app}\Y-code-uninstall.exe"

#if InstallMode != "cli"
[Icons]
; 标准程序组入口，由 {group} 自动适配用户级或机器级开始菜单。
Name: "{group}\星瑶code"; Filename: "{app}\Y-code.exe"; WorkingDir: "{app}"
Name: "{group}\卸载 星瑶Code"; Filename: "{uninstallexe}"
; 按需求在开始菜单 Programs 根目录创建对应范围的入口。
Name: "{userprograms}\星瑶code"; Filename: "{app}\Y-code.exe"; WorkingDir: "{app}"; Check: not IsAdminInstallMode
Name: "{commonprograms}\星瑶code"; Filename: "{app}\Y-code.exe"; WorkingDir: "{app}"; Check: IsAdminInstallMode
; {autodesktop} 自动选择当前用户桌面或公共桌面。
Name: "{autodesktop}\星瑶code"; Filename: "{app}\Y-code.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
; 仅在交互式安装完成页提供启动选项，不等待应用退出。
Filename: "{app}\Y-code.exe"; Description: "立即运行 星瑶Code"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent
#endif

[Code]
const
  // 注册表 PATH 读取/写入及配置播种所用的 Win32 常量。
  KEY_QUERY_VALUE = $0001;
  KEY_SET_VALUE = $0002;
  ERROR_SUCCESS = 0;
  ERROR_FILE_NOT_FOUND = 2;
  ERROR_PATH_NOT_FOUND = 3;
  ERROR_MORE_DATA = 234;
  REG_SZ = 1;
  REG_EXPAND_SZ = 2;
  REG_OPTION_NON_VOLATILE = 0;
  GENERIC_WRITE = $40000000;
  CREATE_NEW = 1;
  INVALID_HANDLE_VALUE = $FFFFFFFF;
  // 刷新 Windows Explorer 图标缓存所用的 Shell 常量。
  SHCNE_UPDATEITEM = $00002000;
  SHCNE_ASSOCCHANGED = $08000000;
  SHCNF_IDLIST = $0000;
  SHCNF_PATHW = $0005;
  SHCNF_FLUSH = $1000;
  StateSubKey = 'Software\星瑶\星瑶Code\Inno';

// 直接调用 Unicode Win32 API，以保留 PATH 原有的注册表字符串类型。
function RegOpenKeyExW(hKey: LongWord; lpSubKey: String;
  ulOptions, samDesired: LongWord; var phkResult: LongWord): Longint;
  external 'RegOpenKeyExW@advapi32.dll stdcall';

function RegCreateKeyExW(hKey: LongWord; lpSubKey: String;
  Reserved: LongWord; lpClass: String; dwOptions, samDesired: LongWord;
  lpSecurityAttributes: LongWord; var phkResult: LongWord;
  lpdwDisposition: LongWord): Longint;
  external 'RegCreateKeyExW@advapi32.dll stdcall';

function RegQueryValueExW(hKey: LongWord; lpValueName: String;
  lpReserved: LongWord; var lpType: LongWord; lpData: String;
  var lpcbData: LongWord): Longint;
  external 'RegQueryValueExW@advapi32.dll stdcall';

function RegSetValueExW(hKey: LongWord; lpValueName: String;
  Reserved, dwType: LongWord; lpData: String; cbData: LongWord): Longint;
  external 'RegSetValueExW@advapi32.dll stdcall';

function RegCloseKey(hKey: LongWord): Longint;
  external 'RegCloseKey@advapi32.dll stdcall';

function SendMessageTimeoutW(hWnd: LongWord; Msg, wParam: LongWord;
  lParam: String; fuFlags, uTimeout: LongWord;
  var lpdwResult: LongWord): LongWord;
  external 'SendMessageTimeoutW@user32.dll stdcall';

// CREATE_NEW 保证已存在文件（包括符号链接）绝不会被覆盖。
function CreateFileW(lpFileName: String; dwDesiredAccess, dwShareMode: LongWord;
  lpSecurityAttributes, dwCreationDisposition, dwFlagsAndAttributes: LongWord;
  hTemplateFile: LongWord): LongWord;
  external 'CreateFileW@kernel32.dll stdcall';

function WriteFile(hFile: LongWord; lpBuffer: AnsiString;
  nNumberOfBytesToWrite: LongWord; var lpNumberOfBytesWritten: LongWord;
  lpOverlapped: LongWord): Longint;
  external 'WriteFile@kernel32.dll stdcall';

function CloseHandle(hObject: LongWord): Longint;
  external 'CloseHandle@kernel32.dll stdcall';

procedure SHChangeNotifyPath(wEventId: Longint; uFlags: LongWord;
  dwItem1: String; dwItem2: LongWord);
  external 'SHChangeNotify@shell32.dll stdcall';

procedure SHChangeNotifyNull(wEventId: Longint; uFlags: LongWord;
  dwItem1, dwItem2: LongWord);
  external 'SHChangeNotify@shell32.dll stdcall';

function GetPathRootKey: Integer;
begin
  if IsAdminInstallMode then
    Result := HKEY_LOCAL_MACHINE
  else
    Result := HKEY_CURRENT_USER;
end;

function GetPathSubKey: String;
begin
  if IsAdminInstallMode then
    Result := 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'
  else
    Result := 'Environment';
end;

function GetStateRootKey: Integer;
begin
  Result := GetPathRootKey;
end;

procedure BroadcastEnvironmentChange;
var
  MsgResult: LongWord;
begin
  // 让安装后新启动的终端和进程及时看到 PATH，无需重启安装器。
  SendMessageTimeoutW($FFFF, $001A, 0, 'Environment', $0002, 1000, MsgResult);
end;

function NormalizePathEntry(const Value: String): String;
var
  Entry: String;
begin
  Entry := Trim(Value);
  if (Length(Entry) >= 2) and (Entry[1] = '"') and
     (Entry[Length(Entry)] = '"') then
    Entry := Copy(Entry, 2, Length(Entry) - 2);
  Result := RemoveBackslashUnlessRoot(Trim(Entry));
end;

function PathContainsEntry(const PathValue, WantedPath: String): Boolean;
var
  Remaining, Entry, NormalizedWanted: String;
  Separator: Integer;
begin
  Result := False;
  Remaining := PathValue;
  NormalizedWanted := NormalizePathEntry(WantedPath);
  while True do
  begin
    Separator := Pos(';', Remaining);
    if Separator > 0 then
    begin
      Entry := Copy(Remaining, 1, Separator - 1);
      Remaining := Copy(Remaining, Separator + 1, MaxInt);
    end
    else
    begin
      Entry := Remaining;
      Remaining := '';
    end;
    if CompareText(NormalizePathEntry(Entry), NormalizedWanted) = 0 then
    begin
      Result := True;
      Exit;
    end;
    if Separator = 0 then
      Exit;
  end;
end;

function RemovePathEntry(const PathValue, UnwantedPath: String): String;
var
  Remaining, Entry, NormalizedUnwanted: String;
  Separator: Integer;
begin
  Result := '';
  Remaining := PathValue;
  NormalizedUnwanted := NormalizePathEntry(UnwantedPath);
  while True do
  begin
    Separator := Pos(';', Remaining);
    if Separator > 0 then
    begin
      Entry := Copy(Remaining, 1, Separator - 1);
      Remaining := Copy(Remaining, Separator + 1, MaxInt);
    end
    else
    begin
      Entry := Remaining;
      Remaining := '';
    end;
    // 只移除完整匹配的目录项，不碰其它 PATH 内容。
    if CompareText(NormalizePathEntry(Entry), NormalizedUnwanted) <> 0 then
    begin
      if Result <> '' then
        Result := Result + ';';
      Result := Result + Entry;
    end;
    if Separator = 0 then
      Exit;
  end;
end;

function ReadPathValue(var PathValue: String; var ValueType: LongWord): Boolean;
var
  KeyHandle, DataSize: LongWord;
  Status: Longint;
begin
  Result := False;
  PathValue := '';
  ValueType := REG_EXPAND_SZ;
  KeyHandle := 0;

  Status := RegOpenKeyExW(GetPathRootKey, GetPathSubKey, 0,
    KEY_QUERY_VALUE, KeyHandle);
  if (Status = ERROR_FILE_NOT_FOUND) or (Status = ERROR_PATH_NOT_FOUND) then
  begin
    Result := True;
    Exit;
  end;
  if Status <> ERROR_SUCCESS then
  begin
    Log('无法打开 PATH 注册表项，跳过 PATH 修改。');
    Exit;
  end;
  try
    DataSize := 0;
    Status := RegQueryValueExW(KeyHandle, 'Path', 0, ValueType, '', DataSize);
    if Status = ERROR_FILE_NOT_FOUND then
    begin
      ValueType := REG_EXPAND_SZ;
      Result := True;
      Exit;
    end;
    if ((Status <> ERROR_SUCCESS) and (Status <> ERROR_MORE_DATA)) or
       ((ValueType <> REG_SZ) and (ValueType <> REG_EXPAND_SZ)) then
    begin
      Log('PATH 不存在、不可读取或不是字符串类型，跳过 PATH 修改。');
      Exit;
    end;

    if DataSize = 0 then
    begin
      Result := True;
      Exit;
    end;
    SetLength(PathValue, (DataSize div 2) + 1);
    Status := RegQueryValueExW(KeyHandle, 'Path', 0, ValueType,
      PathValue, DataSize);
    if Status <> ERROR_SUCCESS then
    begin
      Log('读取 PATH 内容失败，跳过 PATH 修改。');
      Exit;
    end;
    SetLength(PathValue, DataSize div 2);
    while (Length(PathValue) > 0) and (PathValue[Length(PathValue)] = #0) do
      SetLength(PathValue, Length(PathValue) - 1);
    Result := True;
  finally
    RegCloseKey(KeyHandle);
  end;
end;

function WritePathValue(const PathValue: String; ValueType: LongWord): Boolean;
var
  KeyHandle: LongWord;
  Status: Longint;
begin
  Result := False;
  KeyHandle := 0;
  Status := RegCreateKeyExW(GetPathRootKey, GetPathSubKey, 0, '',
    REG_OPTION_NON_VOLATILE, KEY_SET_VALUE, 0, KeyHandle, 0);
  if Status <> ERROR_SUCCESS then
  begin
    Log('无法创建或打开 PATH 注册表项。');
    Exit;
  end;
  try
    Status := RegSetValueExW(KeyHandle, 'Path', 0, ValueType,
      PathValue, (Length(PathValue) + 1) * 2);
    if Status <> ERROR_SUCCESS then
    begin
      Log('写入 PATH 注册表值失败。');
      Exit;
    end;
    Result := True;
    BroadcastEnvironmentChange;
  finally
    RegCloseKey(KeyHandle);
  end;
end;

procedure SaveCliPathState(const InstallDir: String);
var
  RootKey: Integer;
begin
  // 代码写入的状态由卸载事件读取并清除；只保存非敏感的安装路径。
  RootKey := GetStateRootKey;
  if not RegWriteDWordValue(RootKey, StateSubKey, 'CLIPathEnabled', 1) then
    Log('无法记录命令行 PATH 状态。');
  if not RegWriteStringValue(RootKey, StateSubKey, 'CLIPathInstallDir', InstallDir) then
    Log('无法记录命令行安装目录。');
end;

procedure DeleteCliPathState;
var
  RootKey: Integer;
begin
  RootKey := GetStateRootKey;
  RegDeleteValue(RootKey, StateSubKey, 'CLIPathEnabled');
  RegDeleteValue(RootKey, StateSubKey, 'CLIPathInstallDir');
  RegDeleteKeyIfEmpty(RootKey, StateSubKey);
end;

procedure RemoveConfiguredCliPath;
var
  RootKey: Integer;
  Enabled: LongWord;
  InstallDir, OldPath, NewPath: String;
  ValueType: LongWord;
begin
  RootKey := GetStateRootKey;
  if not RegQueryDWordValue(RootKey, StateSubKey, 'CLIPathEnabled', Enabled) or
     (Enabled <> 1) then
    Exit;
  if not RegQueryStringValue(RootKey, StateSubKey, 'CLIPathInstallDir', InstallDir) or
     (InstallDir = '') then
    Exit;
  if Pos(';', InstallDir) > 0 then
  begin
    Log('记录的安装目录含分号，为避免修改其它 PATH 项而跳过清理。');
    Exit;
  end;
  if not ReadPathValue(OldPath, ValueType) then
    Exit;
  NewPath := RemovePathEntry(OldPath, InstallDir);
  if NewPath <> OldPath then
  begin
    if WritePathValue(NewPath, ValueType) then
      Log('已从 PATH 移除星瑶命令行安装目录。')
    else
      Log('PATH 清理失败，请手动检查安装目录项。');
  end;
end;

function IsCliSelected: Boolean;
begin
#if InstallMode == "cli"
  Result := True;
#else
  Result := IsTaskSelected('cli');
#endif
end;

procedure ConfigureCliPath;
var
  InstallDir, PathValue: String;
  ValueType: LongWord;
begin
  if not IsCliSelected then
  begin
    // 升级时若取消命令行版，同时清理由本安装器先前添加的 PATH。
    RemoveConfiguredCliPath;
    DeleteCliPathState;
    Exit;
  end;

  InstallDir := ExpandConstant('{app}');
  if Pos(';', InstallDir) > 0 then
  begin
    Log('安装路径不能包含分号，已跳过 PATH 配置。');
    Exit;
  end;
  if not ReadPathValue(PathValue, ValueType) then
    Exit;

  if not PathContainsEntry(PathValue, InstallDir) then
  begin
    if PathValue <> '' then
      PathValue := PathValue + ';';
    PathValue := PathValue + InstallDir;
    if not WritePathValue(PathValue, ValueType) then
      Exit;
    Log('已将星瑶命令行安装目录加入 PATH。');
  end
  else
    Log('星瑶命令行安装目录已存在于 PATH，无需重复添加。');
  SaveCliPathState(InstallDir);
end;

procedure SeedUserConfig;
var
  UserDir, ConfigPath: String;
  Content: AnsiString;
  FileHandle, BytesWritten: LongWord;
begin
  // 与原 seed_user_config 一致：仅在配置不存在时播种，不覆盖用户设置。
  UserDir := GetEnv('USERPROFILE');
  if UserDir = '' then
  begin
    Log('无法确定用户主目录，跳过初始配置播种。');
    Exit;
  end;
  UserDir := AddBackslash(UserDir) + '.ycode';
  ConfigPath := UserDir + '\config.json';
  if not ForceDirectories(UserDir) then
  begin
    Log('无法创建用户配置目录，跳过初始配置播种。');
    Exit;
  end;

  FileHandle := CreateFileW(ConfigPath, GENERIC_WRITE, 0, 0,
    CREATE_NEW, FILE_ATTRIBUTE_NORMAL, 0);
  if FileHandle = INVALID_HANDLE_VALUE then
  begin
    // 已存在（含已存在的重解析点）属于正常升级情形，直接保留。
    Log('用户配置已存在或无法新建，未覆盖 config.json。');
    Exit;
  end;
  try
    // 干净配置只含 ASCII，因此 AnsiString 字节序列同时也是合法 UTF-8。
    Content := '{"active_model_id": null, "providers": []}';
    BytesWritten := 0;
    if (WriteFile(FileHandle, Content, Length(Content), BytesWritten, 0) = 0) or
       (BytesWritten <> LongWord(Length(Content))) then
    begin
      CloseHandle(FileHandle);
      FileHandle := INVALID_HANDLE_VALUE;
      DeleteFile(ConfigPath);
      Log('写入初始配置失败，已移除不完整文件。');
      Exit;
    end;
    Log('已创建干净的星瑶用户配置。');
  finally
    if FileHandle <> INVALID_HANDLE_VALUE then
      CloseHandle(FileHandle);
  end;
end;

procedure DeleteLegacyLink(const LinkPath: String);
begin
  if FileExists(LinkPath) then
  begin
    if DeleteFile(LinkPath) then
      Log('已移除旧版快捷方式：' + LinkPath)
    else
      Log('无法移除旧版快捷方式：' + LinkPath);
  end;
end;

procedure DeleteLegacyShortcuts;
begin
  // 清理 tkinter 安装器遗留的桌面和开始菜单快捷方式。
  DeleteLegacyLink(ExpandConstant('{userdesktop}\Y-code.lnk'));
  DeleteLegacyLink(ExpandConstant('{userdesktop}\Y-code CLI.lnk'));
  DeleteLegacyLink(ExpandConstant('{userprograms}\Y-code.lnk'));
  DeleteLegacyLink(ExpandConstant('{userprograms}\Y-code CLI.lnk'));
  if IsAdminInstallMode then
  begin
    DeleteLegacyLink(ExpandConstant('{commondesktop}\Y-code.lnk'));
    DeleteLegacyLink(ExpandConstant('{commondesktop}\Y-code CLI.lnk'));
    DeleteLegacyLink(ExpandConstant('{commonprograms}\Y-code.lnk'));
    DeleteLegacyLink(ExpandConstant('{commonprograms}\Y-code CLI.lnk'));
  end;
end;

procedure NotifyShellItemUpdated(const ItemPath: String);
begin
  if (ItemPath <> '') and FileExists(ItemPath) then
    SHChangeNotifyPath(SHCNE_UPDATEITEM, SHCNF_PATHW or SHCNF_FLUSH, ItemPath, 0);
end;

procedure RefreshIconCache;
begin
  // 通知 Windows Explorer 刷新图标缓存，避免同路径覆盖升级后仍显示旧图标。
  NotifyShellItemUpdated(ExpandConstant('{app}\Y-code.exe'));
  NotifyShellItemUpdated(ExpandConstant('{userdesktop}\星瑶code.lnk'));
  NotifyShellItemUpdated(ExpandConstant('{userprograms}\星瑶code.lnk'));
  if IsAdminInstallMode then
  begin
    NotifyShellItemUpdated(ExpandConstant('{commondesktop}\星瑶code.lnk'));
    NotifyShellItemUpdated(ExpandConstant('{commonprograms}\星瑶code.lnk'));
  end;
#if InstallMode != "cli"
  try
    NotifyShellItemUpdated(ExpandConstant('{group}\星瑶code.lnk'));
  except
    // 未创建程序组时跳过
  end;
#endif
  SHChangeNotifyNull(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, 0, 0);
  Log('已通知 Windows Shell 刷新图标缓存。');
end;

procedure StopRunningYCode;
var
  ResultCode: Integer;
  PSCmd: String;
begin
  PSCmd := '-NoProfile -NonInteractive -WindowStyle Hidden -Command "' +
    'foreach ($name in @(''Y-code'', ''ycode'')) { ' +
    '  Get-Process -Name $name -ErrorAction SilentlyContinue | ForEach-Object { ' +
    '    try { $_.CloseMainWindow() | Out-Null } catch {} ' +
    '  } ' +
    '}; ' +
    'for ($i = 0; $i -lt 15; $i++) { ' +
    '  $alive = Get-Process -Name ''Y-code'',''ycode'' -ErrorAction SilentlyContinue; ' +
    '  if (-not $alive) { break }; ' +
    '  Start-Sleep -Milliseconds 100 ' +
    '}; ' +
    'Get-Process -Name ''Y-code'',''ycode'' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; ' +
    'Start-Sleep -Milliseconds 300"';
  Exec('powershell.exe', PSCmd, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopRunningYCode;
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  StopRunningYCode;
  Result := True;
end;

procedure DeleteLegacyUninstallKey(RootKey: Integer; const KeyName: String);
var
  SubKey: String;
begin
  SubKey := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\' + KeyName;
  if RegKeyExists(RootKey, SubKey) then
  begin
    if RegDeleteKeyIncludingSubkeys(RootKey, SubKey) then
      Log('已移除旧版卸载注册表项：' + SubKey)
    else
      Log('无法移除旧版卸载注册表项：' + SubKey);
  end;
end;

procedure DeleteLegacyUninstallKeys;
begin
  // 清理旧版 tkinter 安装器写入的卸载入口，避免升级后「已安装的应用」出现双条目。
  DeleteLegacyUninstallKey(HKEY_CURRENT_USER, 'Y-code');
  DeleteLegacyUninstallKey(HKEY_CURRENT_USER, 'Y-code-CLI');
  DeleteLegacyUninstallKey(HKEY_CURRENT_USER, 'Y-code-TUI');
  if IsAdminInstallMode then
  begin
    DeleteLegacyUninstallKey(HKEY_LOCAL_MACHINE, 'Y-code');
    DeleteLegacyUninstallKey(HKEY_LOCAL_MACHINE, 'Y-code-CLI');
    DeleteLegacyUninstallKey(HKEY_LOCAL_MACHINE, 'Y-code-TUI');
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    // 初始化失败不撤销已完成的文件安装，只记录日志供后续排查。
    try
      SeedUserConfig;
    except
      Log('初始化用户配置失败：' + GetExceptionMessage);
    end;
    try
      DeleteLegacyShortcuts;
    except
      Log('旧版快捷方式清理失败：' + GetExceptionMessage);
    end;
    try
      DeleteLegacyUninstallKeys;
    except
      Log('旧版卸载注册表清理失败：' + GetExceptionMessage);
    end;
    try
      ConfigureCliPath;
    except
      Log('PATH 配置失败：' + GetExceptionMessage);
    end;
    try
      RefreshIconCache;
    except
      Log('刷新图标缓存失败：' + GetExceptionMessage);
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    // Inno 按安装清单删除文件和图标；这里补清 PATH 与旧版未纳管入口。
    try
      RemoveConfiguredCliPath;
    except
      Log('卸载时 PATH 清理失败：' + GetExceptionMessage);
    end;
    try
      DeleteLegacyShortcuts;
    except
      Log('卸载时旧版快捷方式清理失败：' + GetExceptionMessage);
    end;
    try
      DeleteLegacyUninstallKeys;
    except
      Log('卸载时旧版卸载注册表清理失败：' + GetExceptionMessage);
    end;
    DeleteCliPathState;
  end;
end;
