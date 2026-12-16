@echo off
rem Refill build wrapper (2026-12-15): TEMP and TMP on D: (never C:), then the frozen bugs-work/build.cmd unchanged (copied as build.cmd).
set TEMP=D:\fps-slr\bugs-2026-12\vortex_arena\refill-2026-12-14\dotnet-temp
set TMP=D:\fps-slr\bugs-2026-12\vortex_arena\refill-2026-12-14\dotnet-temp
call "%~dp0build.cmd" %1
exit /b %errorlevel%
