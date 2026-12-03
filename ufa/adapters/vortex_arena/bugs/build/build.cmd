@echo off
rem Build one bug tree of Vortex Arena (2026-12-03). SDK 9.0.203 pinned by global.json in the tree, offline nuget, PathMap so the hook only build equals the CORE clean pin by hash.
setlocal
set DOTNET_CLI_TELEMETRY_OPTOUT=1
set DOTNET_NOLOGO=1
cd /d %1
"C:\Program Files\dotnet\dotnet.exe" build VortexArena.csproj -c Debug --nologo -v q --configfile nuget.offline.config "-p:PathMap=%~1=D:\fps-slr\adapters\work\R15601\build"
exit /b %errorlevel%
