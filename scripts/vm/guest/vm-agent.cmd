@echo off
rem vm-agent.cmd - guest-side shim started by vmrun. Arguments: action (deploy, launch or run), share name, job name.
rem Arguments are plain names only. vmrun wraps each one in quotes; the tilde modifier below strips them.
rem Do not write a percent sign in these comments: cmd expands it even inside rem lines.
rem The agent's own output goes to C:\vm-results\agent-JOB.log and is copied to the share's results folder.
if not exist C:\vm-results mkdir C:\vm-results
powershell -NoProfile -ExecutionPolicy Bypass -File C:\vm-tools\guest-agent.ps1 -Action %~1 -Share %~2 -Name %~3 > C:\vm-results\agent-%~3.log 2>&1
set RC=%ERRORLEVEL%
copy /y C:\vm-results\agent-%~3.log "\\vmware-host\Shared Folders\%~2\results\agent-%~3.log" > nul
exit /b %RC%
