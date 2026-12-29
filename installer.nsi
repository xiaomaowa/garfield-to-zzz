Unicode True
!include "MUI2.nsh"
Name "Garfield to ZZZ"
OutFile "..\dist\GarfieldToZZZ-Setup-1.4.7.exe"
InstallDir "$LOCALAPPDATA\Programs\GarfieldToZZZ"
InstallDirRegKey HKCU "Software\ResumeMailAssistant" "InstallDir"
RequestExecutionLevel user
SetCompressor zlib
VIProductVersion "1.4.7.0"
VIAddVersionKey "ProductName" "Garfield to ZZZ"
VIAddVersionKey "FileVersion" "1.4.7"
VIAddVersionKey "ProductVersion" "1.4.7"
!define MUI_ABORTWARNING
!define MUI_ICON "assets\icon.ico"
!define MUI_UNICON "assets\icon.ico"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\GarfieldToZZZ.exe"
!define MUI_FINISHPAGE_RUN_TEXT "立即运行Garfield to ZZZ"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
Section "Install"
  SetOutPath "$INSTDIR"
  File /r "dist\GarfieldToZZZ\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$DESKTOP\Garfield to ZZZ.lnk" "$INSTDIR\GarfieldToZZZ.exe" "" "$INSTDIR\GarfieldToZZZ.exe" 0
  CreateDirectory "$SMPROGRAMS\Garfield to ZZZ"
  CreateShortcut "$SMPROGRAMS\Garfield to ZZZ\Garfield to ZZZ.lnk" "$INSTDIR\GarfieldToZZZ.exe" "" "$INSTDIR\GarfieldToZZZ.exe" 0
  CreateShortcut "$SMPROGRAMS\Garfield to ZZZ\卸载Garfield to ZZZ.lnk" "$INSTDIR\Uninstall.exe" "" "$INSTDIR\Uninstall.exe" 0
  WriteRegStr HKCU "Software\ResumeMailAssistant" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ResumeMailAssistant" "DisplayName" "Garfield to ZZZ"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ResumeMailAssistant" "DisplayVersion" "1.4.7"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ResumeMailAssistant" "Publisher" "GarfieldToZZZ"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ResumeMailAssistant" "DisplayIcon" "$INSTDIR\GarfieldToZZZ.exe,0"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ResumeMailAssistant" "UninstallString" "$\"$INSTDIR\Uninstall.exe$\""
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ResumeMailAssistant" "InstallLocation" "$INSTDIR"
SectionEnd
Section "Uninstall"
  RMDir /r "$INSTDIR"
  Delete "$DESKTOP\Garfield to ZZZ.lnk"
  RMDir /r "$SMPROGRAMS\Garfield to ZZZ"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ResumeMailAssistant"
  DeleteRegKey HKCU "Software\ResumeMailAssistant"
SectionEnd
