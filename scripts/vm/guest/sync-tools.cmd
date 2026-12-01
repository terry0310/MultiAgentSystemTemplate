@echo off
rem sync-tools.cmd - bootstrap run from the host share: sync-tools.cmd <share-name>
rem Mirrors <share>\tools to C:\vm-tools, so later steps run from local paths only.
robocopy "\\vmware-host\Shared Folders\%~1\tools" "C:\vm-tools" /MIR /NP /R:1 /W:1 > "\\vmware-host\Shared Folders\%~1\results\sync-tools.log" 2>&1
if %ERRORLEVEL% GEQ 8 exit /b 1
exit /b 0
