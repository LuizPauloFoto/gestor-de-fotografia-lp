Unicode true
!define APP "Gestao de Casamentos LP"
!ifndef VER
  !define VER "1.0.0"
!endif
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\GestaoCasamentosLP"
Name "${APP} ${VER}"
OutFile "..\dist\Gestao-Casamentos-LP-Setup-${VER}.exe"
InstallDir "$LOCALAPPDATA\Programs\${APP}"
InstallDirRegKey HKCU "Software\GestaoCasamentosLP" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
Icon "..\build\icon.ico"
UninstallIcon "..\build\icon.ico"
VIProductVersion "${VER}.0"
VIAddVersionKey /LANG=1046 "ProductName" "${APP}"
VIAddVersionKey /LANG=1046 "FileDescription" "Instalador do ${APP}"
VIAddVersionKey /LANG=1046 "FileVersion" "${VER}"
VIAddVersionKey /LANG=1046 "ProductVersion" "${VER}"
VIAddVersionKey /LANG=1046 "CompanyName" "Luiz Paulo"
VIAddVersionKey /LANG=1046 "LegalCopyright" "Luiz Paulo"

!include "MUI2.nsh"
!define MUI_ICON "..\build\icon.ico"
!define MUI_UNICON "..\build\icon.ico"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION AbrirApp
!define MUI_FINISHPAGE_RUN_TEXT "Abrir o Gestão de Casamentos agora"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "PortugueseBR"

Function AbrirApp
  SetOutPath "$INSTDIR\programa"
  Exec '"$INSTDIR\python\python.exe" "$INSTDIR\programa\app.py"'
FunctionEnd

Function .onInit
  ; o programa precisa estar fechado para atualizar (a janela preta do sistema usa o python.exe daqui)
  IfFileExists "$INSTDIR\python\python.exe" 0 ok
    MessageBox MB_OK|MB_ICONINFORMATION "Se o Gestão de Casamentos estiver aberto, feche a janela preta dele antes de continuar. Depois clique em OK."
  ok:
FunctionEnd

Section "Instalar"
  SetOutPath "$INSTDIR"
  ; troca o código do programa; o Python e os pacotes já instalados nele ficam. Os DADOS ficam em %APPDATA%, fora daqui.
  RMDir /r "$INSTDIR\programa"
  SetOutPath "$INSTDIR\python"
  File /r "..\dist\python\*.*"
  SetOutPath "$INSTDIR\programa"
  File /r "..\dist\programa\*.*"
  SetOutPath "$INSTDIR"
  File "..\build\icon.ico"
  WriteUninstaller "$INSTDIR\Desinstalar.exe"
  SetOutPath "$INSTDIR\programa"
  CreateShortcut "$DESKTOP\${APP}.lnk" "$INSTDIR\python\python.exe" '"$INSTDIR\programa\app.py"' "$INSTDIR\icon.ico" 0 SW_SHOWMINIMIZED
  CreateDirectory "$SMPROGRAMS"
  CreateShortcut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\python\python.exe" '"$INSTDIR\programa\app.py"' "$INSTDIR\icon.ico" 0 SW_SHOWMINIMIZED
  WriteRegStr HKCU "Software\GestaoCasamentosLP" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "${APP}"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "${VER}"
  WriteRegStr HKCU "${UNKEY}" "Publisher" "Luiz Paulo"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\icon.ico"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegStr HKCU "${UNKEY}" "QuietUninstallString" '"$INSTDIR\Desinstalar.exe" /S'
  WriteRegStr HKCU "${UNKEY}" "URLInfoAbout" "https://github.com/LuizPauloFoto/gestor-de-fotografia-lp"
  SectionGetSize 0 $0
  WriteRegDWORD HKCU "${UNKEY}" "EstimatedSize" $0
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\${APP}.lnk"
  Delete "$SMPROGRAMS\${APP}.lnk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${UNKEY}"
  DeleteRegKey HKCU "Software\GestaoCasamentosLP"
  ; dados: apaga tudo de %APPDATA%\Gestao de Casamentos, MENOS a pasta "backup" (os .zip de backup ficam)
  IfSilent fim
  MessageBox MB_YESNO|MB_ICONQUESTION "Apagar também os seus dados (casamentos, clientes, fotos e configurações)?$\n$\nOs arquivos de backup serão mantidos em:$\n$APPDATA\Gestao de Casamentos\backup" IDNO fim
  FindFirst $0 $1 "$APPDATA\Gestao de Casamentos\*.*"
  laco:
    StrCmp $1 "" feito
    StrCmp $1 "." proximo
    StrCmp $1 ".." proximo
    StrCmp $1 "backup" proximo
    IfFileExists "$APPDATA\Gestao de Casamentos\$1\*.*" 0 arquivo
      RMDir /r "$APPDATA\Gestao de Casamentos\$1"
      Goto proximo
    arquivo:
      Delete "$APPDATA\Gestao de Casamentos\$1"
    proximo:
    FindNext $0 $1
    Goto laco
  feito:
  FindClose $0
  fim:
SectionEnd
