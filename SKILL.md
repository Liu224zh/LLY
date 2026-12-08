---
name: archive-tools
description: 压缩与解压缩工具包。当用户需要压缩文件或文件夹（zip、tar.gz、7z 等）、解压缩任意常见压缩包（zip、tar 系列、7z、rar、cab、iso、zst、gz/bz2/xz、docx/epub/jar 等容器）、或查看压缩包内容列表时使用。使用 Python 标准库 + 可选库自动安装 + 系统工具兜底的三层策略，不依赖 zip/unzip 命令，正确处理中文文件名编码，并防止路径穿越攻击。
---

# Archive Tools 压缩与解压缩

本 Skill 提供两个 Python 脚本完成压缩包的创建、解压与预览，**不依赖系统 zip/unzip 命令**，采用三层降级策略尽可能覆盖格式：

| 层级 | 机制 | 覆盖格式 | 前提 |
|---|---|---|---|
| 1 | Python 标准库（优先，离线可用） | zip（含 docx/xlsx/pptx/epub/jar/apk 等容器）、tar/tar.gz/tar.bz2/tar.xz、单文件 gz/bz2/xz | 无 |
| 2 | 可选库自动 pip 安装 | 7z（py7zr）、zst（zstandard）、iso（pycdlib）、rar（rarfile） | 沙箱有网络 |
| 3 | 系统命令兜底 | 7z/rar/cab/iso/zst（tar.exe=libarchive、7z、expand、cabextract、zstd） | 沙箱内有对应命令 |

## 使用场景

- 用户要求「压缩 / 打包」文件或文件夹
- 用户要求「解压 / 解压缩」压缩包并取出文件
- 用户想先看看压缩包里有什么（列出内容清单）
- 上游生成的产物需要打包输出给用户下载

## 工作流程

1. 确认用户要压缩还是解压，以及源路径和目标路径。路径一律使用绝对路径。
2. 执行本 Skill 目录下对应的脚本（脚本位于 `scripts/` 子目录，按需读取）。
3. 把命令输出（成功信息、文件清单、错误）转述给用户，不要只回一句"完成了"。
4. 若脚本提示某格式不可用（如 rar 且无任何兜底工具），明确告知用户原因，并建议改用 zip/tar.gz。

## 脚本用法

### 压缩：scripts/compress.py

```bash
# 把一个文件夹打包为 zip（默认输出到源路径旁边，同名 .zip）
python scripts/compress.py --source /workspace/我的项目

# 显式指定输出路径
python scripts/compress.py --source /workspace/我的项目 --output /workspace/成品.zip

# 打包多个文件/目录（可混用文件与目录）
python scripts/compress.py --source /workspace/a.docx /workspace/b.xlsx --output /workspace/汇总.zip

# 指定格式：zip（默认）、tar、tar.gz、tar.bz2、tar.xz、7z
python scripts/compress.py --source /workspace/logs --format tar.gz --output /workspace/logs.tar.gz
python scripts/compress.py --source /workspace/交付物 --format 7z --output /workspace/交付物.7z
```

### 解压：scripts/extract.py

```bash
# 解压到指定目录（目录不存在会自动创建）
python scripts/extract.py --archive /workspace/资料.zip --output /workspace/资料/

# 加密压缩包
python scripts/extract.py --archive /workspace/机密.zip --password 我的密码

# 只列出内容不解压（zip/tar/7z 支持）
python scripts/extract.py --archive /workspace/资料.zip --list
```

扩展名识别的格式：`.zip .jar .apk .epub .docx .xlsx .pptx .odt .ods .odp .whl`（zip 容器）、`.tar .tar.gz/.tgz .tar.bz2/.tbz2 .tar.xz/.txz .tar.zst/.tzst`、`.7z`、`.rar`、`.cab`、`.iso`、`.zst`、`.gz .bz2 .xz`（单文件流，若内容是 tar 会自动继续解包）。后缀缺失或被改名时自动用魔数嗅探兜底。

## 关键实现说明

- **中文文件名**：解压 zip 时自动检测。若未标注 UTF-8（Windows 资源管理器打包常见），按 cp437 → GBK 回转修复乱码，再依次尝试 UTF-8、Big5。
- **压缩侧**：zipfile 自动写入 UTF-8 标志位，跨平台解压不乱码；7z 使用 LZMA2 极限压缩。
- **安全**：解压前校验每个成员路径，拒绝绝对路径与 `..` 路径穿越（Zip Slip）。

## 注意事项

- **rar 限制**：RAR 压缩算法是专有的，纯 Python 无法解码。脚本会依次尝试 tar.exe(libarchive)、rarfile+unrar、7z 命令；全部不可用时明确报错，请让用户改用 zip。
- **可选库自动安装**：7z/zst/iso 首次使用时若未装库会自动 `pip install`（需网络）；安装失败时自动降级到系统命令，仍失败则给出明确错误。
- **加密包**：zip 仅支持传统 ZipCrypto（AES 加密 zip 不支持）；7z/rar 支持通过 `--password` 解密。
- 目标目录已有同名文件时会被覆盖，必要时先提醒用户。
