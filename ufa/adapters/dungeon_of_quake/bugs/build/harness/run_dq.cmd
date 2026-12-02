@echo off
rem bug phase harness launcher: sets the interpreter and PYTHONPATH (worktree ufa first, the CORE frozen tag archive for core_reflex)
set PYTHONPATH=D:\wt\bugs-dungeon_of_quake;D:\wt\core-verify-arch\dungeon_of_quake;D:\wt\core-reflex\_deps;D:\wt\oq-trial
set PYTHONUNBUFFERED=1
set MSYS_NO_PATHCONV=1
cd /d D:\wt\bugs-dungeon_of_quake
C:\Users\wasif\Documents\GitHub\thesis-env-eval\bridges\piqueserver\.venv\Scripts\python.exe D:\wt\bugs-dungeon_of_quake\bugs-work\harness\dq_run.py %*
