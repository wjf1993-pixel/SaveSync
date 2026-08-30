# SaveSync — 游戏存档云同步工具

把没有云存档的游戏的存档,一键备份到 NAS(WebDAV),在另一台电脑上恢复。支持换用户名/重装系统后准确覆盖。绿色便携版,不写 C 盘。

## 使用

### 1. 设置(第一次用必做)
点工具栏「⚙ 设置」:
- **地址**:NAS WebDAV 地址,如 `https://192.168.1.100:5006/`(群晖 WebDAV Server 默认端口 5006;未写协议默认补 https)
- **用户名 / 密码**:NAS 账号(密码用 Windows DPAPI 加密存储,仅本机本用户可解)
- **忽略证书错误**:NAS 用自签名证书时开启
- 填完点「测试连接」验证

### 2. 添加游戏
点「+ 添加游戏」:
- 选择游戏 exe 或快捷方式(.lnk,自动解析为真实 exe 路径),自动提取图标和名称
- **存档位置**:自动扫描 `%LOCALAPPDATA%\<exe名>` 同名目录;也可点「浏览…」选目录自动换算,或手动填
  - 推荐格式:`LOCALAPPDATA` 锚点 + `游戏名\Save` 相对路径
  - 支持锚点:`LOCALAPPDATA` / `APPDATA` / `USERPROFILE` / `Documents` / `GAME_DIR`(游戏安装目录)/ `CUSTOM`(绝对路径,仅两台电脑路径一致时可用)
- 一个游戏可有多个存档位置

### 3. 备份 / 恢复
- **☁ 备份**:打包存档上传 NAS(自动跳过无变化;右键备份按钮 = 强制备份)。NAS 上保留多个历史版本(默认 5 份,设置可改,最少保留 1 份)
- **☁ 恢复**:从 NAS 下载最新备份,全量替换本地。恢复前旧存档自动移入本地 backup 可回滚(按份数保留,设置可改);本地存档比 NAS 新时会先确认
- 备份/恢复前会自动检测游戏是否在运行(防止存档被占用)
- **显示历史版本**(右键游戏卡片):列出 NAS 上所有备份版本,可恢复或删除指定版本

## NAS 目录结构

```
<webdav根>/savesync/
└── <游戏id>/
    ├── manifest.json                      ← 存档条目定义(恢复时的权威依据)
    └── save_YYYY-MM-DD_HH-MM-SS-mmm.zip   ← 备份版本(平铺,毫秒时间戳,保留 N 份)
```

每次备份只上传一份新 zip(无变化时跳过),超出保留份数自动删最旧。

存档路径按「锚点 + 相对路径」组织,恢复时按当前机器展开,所以两台电脑用户名不同也能准确覆盖。

## 数据位置(绿色便携版)

所有数据都放在 **exe 同目录的 `SaveSync_data\`** 下,不写 C 盘:

```
SaveSync.exe
SaveSync_data/
├── settings.json      ← 设置(含 DPAPI 加密的密码)
├── games.json         ← 游戏列表
├── icons/             ← 游戏图标缓存
├── logs/              ← 日志(保留 7 天)
├── backup/            ← 恢复前的旧存档兜底(按份数保留,设置可改)
└── tmp/               ← 打包/解压临时文件
```

把 `SaveSync.exe` 和 `_internal` 和 `SaveSync_data` 整个文件夹拷走即可迁移,换电脑(同用户名)也能直接用。

> 注意:换电脑后需重新输入 WebDAV 密码(DPAPI 加密仅本机本用户可解)。

## 从 Release 下载

到 [Releases](https://github.com/wjf1993-pixel/SaveSync/releases) 下载 zip,解压即用,无需安装 Python。

## 开发

```bash
# 安装依赖
python -m venv .venv
.venv/Scripts/pip install -e .[dev]

# 运行(开发)
PYTHONPATH= .venv/Scripts/python main.py

# 测试(单元 + wsgidav 本地端到端)
PYTHONPATH= .venv/Scripts/python -m pytest tests/

# 打包 onedir(启动 0.4 秒;onefile 启动 60 秒+ 慎用)
PYTHONPATH= .venv/Scripts/python -m PyInstaller --onedir --windowed --name SaveSync --icon assets/app.ico --paths src main.py
# 产物: dist/SaveSync/(SaveSync.exe + _internal/),运行数据在其下 SaveSync_data/
```
