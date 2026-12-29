@echo off
setlocal
cd /d "%~dp0.."
title Bianying
if exist "D:\Anaconda\condabin\conda.bat" (
    call "D:\Anaconda\condabin\conda.bat" activate bianying
) else (
    call conda.bat activate bianying
)
if errorlevel 1 (
    echo Could not activate the bianying Conda environment.
    pause
    exit /b 1
)
"%CONDA_PREFIX%\python.exe" -u scripts\start_dev.py %*
if errorlevel 1 (
    pause
    exit /b 1
)
