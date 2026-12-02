import { appPath } from '../utils/appPath.js'

export const desktopRelease = {
  "name": "macOS Apple Silicon",
  "description": "macOS 13.0 及以上 · Apple M 系列芯片",
  "icon": appPath("/downloads/apple.svg"),
  "filename": "JingWork-0.2.3-alpha.3.20261202.1-mac-arm64-unsigned.dmg",
  "url": appPath("/downloads/releases/0.2.3-alpha.3.20261202.1/JingWork-0.2.3-alpha.3.20261202.1-mac-arm64-unsigned.dmg"),
  "bytes": 298168260,
  "size": "284 MiB",
  "sha256": "1bbf0336381ad2ddfb7f877627a53b7b6fba6950a3342cd436b91e0aeb621a27",
  "version": "0.2.3-alpha.3.20261202.1",
  "product": "小竞同学",
  "date": "2026-12-02 12:04:50（北京时间）",
  "platform": "macOS Apple Silicon",
  "system": "macOS 13.0 及以上 · Apple M 系列芯片",
  "signing": "安装包未签名；macOS 未经 Apple 公证",
  "status": "内网版"
}

export const otherPlatforms = [
{
  "name": "macOS Intel",
  "description": "Intel 芯片 Mac",
  "icon": appPath("/downloads/apple.svg"),
  "filename": "JingWork-0.2.3-alpha.3.20261202.1-mac-x64-unsigned.dmg",
  "url": appPath("/downloads/releases/0.2.3-alpha.3.20261202.1/JingWork-0.2.3-alpha.3.20261202.1-mac-x64-unsigned.dmg"),
  "bytes": 319885752,
  "size": "305 MiB",
  "sha256": "a477a0682e30584e0248b6dbcd83aaebf7968110c85b4ae4061768e3c801a19a",
  "version": "0.2.3-alpha.3.20261202.1"
},
{
  "name": "Windows x64",
  "description": "Intel / AMD 处理器",
  "icon": appPath("/downloads/windows.svg"),
  "filename": "JingWork-0.2.3-alpha.3.20261202.1-win-x64-unsigned.exe",
  "url": appPath("/downloads/releases/0.2.3-alpha.3.20261202.1/JingWork-0.2.3-alpha.3.20261202.1-win-x64-unsigned.exe"),
  "bytes": 343758246,
  "size": "328 MiB",
  "sha256": "3462e3240c0f5f59fb293147cf25a865e3b923938f67e1ed9f9a81c233ab8d9d",
  "version": "0.2.3-alpha.3.20261202.1"
},
{
  "name": "Windows ARM64",
  "description": "Surface 等 ARM 设备",
  "icon": appPath("/downloads/windows.svg"),
  "filename": "JingWork-0.2.3-alpha.3.20261202.1-win-arm64-unsigned.exe",
  "url": appPath("/downloads/releases/0.2.3-alpha.3.20261202.1/JingWork-0.2.3-alpha.3.20261202.1-win-arm64-unsigned.exe"),
  "bytes": 317467470,
  "size": "303 MiB",
  "sha256": "c8b2177930b4b963d5ebc90824df0632063c9604009d203d7c0103267a3ef0c7",
  "version": "0.2.3-alpha.3.20261202.1"
}
]

export const checksumUrl = appPath("/downloads/releases/0.2.3-alpha.3.20261202.1/SHA256SUMS-all-platforms")
