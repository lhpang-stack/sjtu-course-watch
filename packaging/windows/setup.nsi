Unicode true
RequestExecutionLevel user
SetCompressor zlib
!include "MUI2.nsh"
!include "x64.nsh"
!define APP "SJTU选课助手"
!define DEST "$LOCALAPPDATA\Programs\SJTU Course Watch"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\SJTUCourseWatch"
Name "${APP}"
OutFile "${OUTPUT}"
InstallDir "${DEST}"
!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP}.exe"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "TradChinese"
LangString Existing ${LANG_ENGLISH} "Close the app and uninstall the existing copy in Windows Settings first. Your personal data will be kept. If files remain in the installation folder, move them before retrying."
LangString Existing ${LANG_SIMPCHINESE} "请先退出助手，在 Windows 设置中卸载旧程序。个人数据会保留。如安装目录仍有文件，请移走后重试。"
LangString Existing ${LANG_TRADCHINESE} "請先退出助手，在 Windows 設定中解除安裝舊程式。個人資料會保留。如安裝目錄仍有檔案，請移走後重試。"
LangString Busy ${LANG_ENGLISH} "Close the app and retry."
LangString Busy ${LANG_SIMPCHINESE} "请退出助手后重试。"
LangString Busy ${LANG_TRADCHINESE} "請退出助手後重試。"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP|MB_OK "Windows x64 required"
    Abort
  ${EndIf}
FunctionEnd

Section
  StrCpy $INSTDIR "${DEST}"
  SetRegView 64
  IfFileExists "$INSTDIR\*.*" 0 empty
    MessageBox MB_ICONSTOP|MB_OK "$(Existing)"
    Abort
  empty:
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "${APP}"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\${APP}.exe"
  WriteRegStr HKCU "${KEY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  File /r "payload\*"
  CreateShortCut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\${APP}.exe"
SectionEnd

Section "Uninstall"
  StrCpy $INSTDIR "${DEST}"
  SetRegView 64
  IfFileExists "$INSTDIR\${APP}.exe" 0 cleanup
  retry:
    ClearErrors
    Delete "$INSTDIR\${APP}.exe"
    IfErrors 0 cleanup
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$(Busy)" IDRETRY retry
    Abort
  cleanup:
  !include "cleanup.nsh"
  Delete "$SMPROGRAMS\${APP}.lnk"
  DeleteRegKey HKCU "${KEY}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
