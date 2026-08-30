# SaveSync — 游戏存档 WebDAV 云同步工具 · 设计文档 v0.2

> 状态:设计细化中,未开始编码
> 目标:为一台 Windows 电脑提供「添加游戏 → 一键备份存档到 NAS(WebDAV)/ 一键恢复」的手动同步工具,支持两台电脑间迁移存档

---

## 1. 需求清单

### 1.1 功能需求(MVP)
| # | 功能 | 说明 |
|---|---|---|
| F1 | 添加游戏 | 选 exe 或快捷方式(.lnk),自动提取图标+名称 |
| F2 | 游戏列表 | 卡片显示图标 + 名称 + 上次备份时间 |
| F3 | 存档位置设置 | 每游戏可设多个存档路径,支持环境变量模板 |
| F4 | 运行按钮 | 启动游戏(exe 直接启动) |
| F5 | 云备份 | 打包存档上传 NAS 对应目录,保留历史版本 |
| F6 | 云恢复 | 从 NAS 下载最新备份,精确覆盖本地存档(可回滚) |
| F7 | 总设置 | WebDAV 地址 / 用户名 / 密码(DPAPI 加密)+ 同步选项 |

### 1.2 非目标(MVP 明确不做)
- 文件监控 / 守护进程 / 开机自启 / 托盘常驻
- 双向自动同步与文件级合并(场景是单向手动备份+恢复,冲突靠时间戳提示)
- 增量备份(存档普遍不大,先全量 zip;若后续出现 >2GB 存档再评估)
- 注册表存档的同步(文件系统工具做不到,添加时检测不到目录会提示)
- macOS / Linux 支持

---

## 2. 核心设计决策

### 2.1 NAS 路径格式:锚点 + 相对路径(最关键决策)

**问题**:两台电脑 Windows 用户名大概率不同(`C:\Users\Home` vs `C:\Users\Other`),绝对路径镜像到 NAS 一换机器就全废。

**方案**:本地存档路径存为「锚点 + 相对路径」模板,NAS 上按模板组织。

锚点定义:

| 锚点 | 展开规则 |
|---|---|
| `LOCALAPPDATA` | `%LOCALAPPDATA%` |
| `APPDATA` | `%APPDATA%` |
| `USERPROFILE` | `%USERPROFILE%` |
| `DOCUMENTS` | 已知文件夹 API(SHGetKnownFolderPath) |
| `GAME_DIR` | exe 所在目录(绿色版游戏存档常在安装目录) |
| `CUSTOM` | 原样绝对路径(仅当双机一致时可用,UI 必须提示风险) |

示例:本地 `C:\Users\Home\AppData\Local\MyGame\Save`
→ 存为 `{root: "LOCALAPPDATA", rel: "MyGame\\Save"}`
→ 恢复时展开当前机器的 `%LOCALAPPDATA%` 重新拼接。

**效果**:换用户名、重装系统、换机器,恢复永远准确覆盖到本机对应位置。

### 2.2 备份载体:zip 归档,而非逐文件镜像

| | zip 归档(推荐) | 逐文件镜像 |
|---|---|---|
| 上传 | 单文件一次请求,快 | 每个小文件一次 PUT,WebDAV 延迟叠加,慢 |
| 原子性 | PUT tmp → MOVE,天然原子 | 中途断网目录半同步 |
| 多版本 | 服务器端 COPY,几乎免费 | 需整个目录复制做快照 |
| NAS 可浏览性 | 差(是压缩包) | 好 |
| 恢复 | 下载+解压 | 逐文件下载 |

结论:家用场景选 zip 归档。常见存档(<1GB)全量打包时间可接受;备份前做「变化检测」(对比文件数/总大小/最新 mtime),无变化直接跳过。

### 2.3 NAS 目录结构

```
<webdav根>/savesync/                          ← 全部数据在此目录下
├── manifest.json                             ← 全局说明(可选):生成工具版本、时间
└── <game_id>/
    ├── manifest.json                         ← 权威存档条目定义(与本地 games.json 对应条目同步)
    ├── latest.zip                            ← 最近一次备份
    └── history/
        └── save_YYYYMMDD_HHMMSS.zip          ← 历史版本(时间戳=备份发起时刻)
```

- `game_id` 生成规则:exe 文件名清洗(小写、去扩展名、非字母数字转 `-`),冲突追加 `-2`
- **恢复时以 NAS 上 manifest.json 为权威**——它声明「这份备份的内容来自哪些 root+rel 条目」
- 上传原子性:先 PUT `latest.zip.tmp` 再 MOVE 为 `latest.zip`(WebDAV 标准 MOVE 为服务器端原子操作)
- 历史保留:COPY `latest.zip` → `history/save_<ts>.zip`(服务器端操作,不占上传流量),按 `history_keep`(默认 5)清理最旧

### 2.4 恢复安全策略

1. 下载前冲突检测:NAS `latest.zip` mtime vs 本地存档 max mtime,本地比 NAS 新时警告「将丢失本地更改」
2. 下载后先解压校验(zip-slip 防护:拒绝绝对路径 / `..` / 符号链接条目),校验通过才动本地
3. **当前本地存档先移动到本地 backup**(`SaveSync_data\backup\<游戏id>\<时间戳>\`),再放入 NAS 内容 —— 恢复错误可完整回滚
4. **恢复为全量替换**:把 NAS 备份内容完整复制回本地,本地多出的文件随旧存档一起进入 backup 兜底(不再做严格镜像)
5. backup 按份数清理:每个游戏独立保留最近 `backup_keep`(默认 5)份,恢复后自动淘汰最旧,设置里可手动清空

### 2.5 安全设计

- **密码**:Windows DPAPI(CryptProtectData,ctypes 调用,零额外依赖)加密后存 `settings.json`,仅本机本用户可解
- **证书**:默认校验;家庭 NAS 自签名证书常见,设置里提供「忽略证书错误」开关(默认关,开启时 UI 警告)
- **配置原子写**:所有 JSON 先写 tmp 再 rename,防写一半损坏

---

## 3. 数据模型

### 3.1 `settings.json`(%APPDATA%\SaveSync\settings.json)

```json
{
  "webdav": {
    "url": "https://192.168.1.100:5006/",
    "username": "nasuser",
    "password_enc": "AQAAANCMnd8BFdERjHoAwE/Cl+sBAAAA...",
    "ignore_cert": false
  },
  "sync": {
    "history_keep": 5,   // NAS 历史版本保留份数
    "backup_keep": 5,    // 本地备份保留份数
    "confirm_conflict": true,
    "zip_level": 6
  }
}
```

URL 规范化:未写协议默认补 `https://`,末尾补 `/`;群晖 WebDAV 默认端口 5005(http)/5006(https)。

### 3.2 `games.json`(%APPDATA%\SaveSync\games.json)

```json
{
  "version": 1,
  "games": [
    {
      "id": "elden-ring",
      "name": "艾尔登法环",
      "exe": "D:\\Games\\EldenRing\\eldenring.exe",
      "args": "",
      "icon": "icons\\elden-ring.png",
      "saves": [
        { "root": "LOCALAPPDATA", "rel": "EldenRing\\Saved" }
      ],
      "watch_process": ["eldenring.exe"],
      "last_backup_at": "2026-08-17T12:00:00+08:00",
      "last_backup_stat": { "files": 312, "bytes": 45678901, "max_mtime": "2026-08-16T22:10:00+08:00" },
      "last_restore_at": null
    }
  ]
}
```

字段说明:
- `watch_process`: 备份/恢复前检查的进程名,默认 = exe 文件名(防存档被占用/写一半)
- `last_backup_stat`: 变化检测用,备份后更新

### 3.3 图标缓存
`%APPDATA%\SaveSync\icons\<game_id>.png`,从 exe 提取的最大尺寸图标转存。

---

## 4. 核心流程

### 4.1 添加游戏
1. 文件对话框选 `.exe` / `.lnk`
2. 名称提取:exe 版本信息(ProductName / FileDescription)→ 文件夹名 → 文件名兜底
3. 图标提取:`ExtractIconExW` 取最大尺寸 → PNG 缓存
4. 存档路径:自动扫描 `%LOCALAPPDATA%\<exe名>` 存在则预填;用户可编辑、可多路径
   - 编辑方式:锚点下拉 + 相对路径输入;或「浏览目录」→ 自动匹配锚点换算相对路径(匹配不上落到 CUSTOM 并提示)
5. 写回 games.json(原子写)

### 4.2 云备份(后台线程,卡片显示进度)
1. 连接校验:PROPFIND 根目录;401 → 提示凭据错误;证书错误 → 提示开启忽略开关
2. 进程检测:watch_process 有进程在跑 → 中止,提示先关闭游戏
3. 扫描存档:遍历所有 saves 条目,收集文件数 / 总字节 / max mtime
4. 变化检测:与 `last_backup_stat` 全等则提示「无变化,跳过」(提供强制备份)
5. 打包 zip(本地临时目录;zipfile,`zip_level` 压缩级别,UTF-8 文件名标志)
6. 上传:PUT `latest.zip.tmp` → MOVE `latest.zip`;失败重试 2 次指数退避;残留 tmp 下次先清理
7. 版本保留:COPY → `history/save_<ts>.zip`;PROPFIND 列 history 按名排序,删除超出 `history_keep` 的最旧份
8. 更新 `last_backup_at` / `last_backup_stat`;清理本地临时文件
9. 成功 toast:「已备份 N 个文件 / X MB,耗时 T」

### 4.3 云恢复(后台线程)
1. 连接校验 + 进程检测(同备份)
2. 冲突提示:NAS latest.zip mtime vs 本地存档 max mtime,本地更新 → 警告确认(受 `confirm_conflict` 控制)
3. 下载 latest.zip(PROPFIND 拿到大小,下载后校验一致)
4. 解压到临时目录(zip-slip 防护)
5. 下载 NAS `manifest.json`(权威条目定义);若缺失 → 中止并提示备份异常
6. 逐条目:当前本地存档 → 移动至 `backup\<游戏id>\<ts>\`;临时目录内容复制到存档位置(目录不存在则创建)
7. 更新 `last_restore_at`;按 `backup_keep` 清理本地备份;成功 toast:「恢复完成,原存档已备份到本地 backup,可回滚」

### 4.4 运行游戏
- CreateProcess 启动(exe + args),不等待退出
- exe 路径失效 → 弹窗提示「重新定位」

---

## 5. UI 设计

### 5.1 主窗口(~960×640,可缩放)
```
┌──────────────────────────────────────────────────────┐
│ [+ 添加游戏]  [⚙ 总设置]             状态: 就绪       │
├──────────────────────────────────────────────────────┤
│ ┌────────────┐ ┌────────────┐ ┌────────────┐          │
│ │   [图标]   │ │   [图标]   │ │  (空卡片)  │          │
│ │  游戏名    │ │  游戏名    │ │  点击添加  │          │
│ │ 上次备份…  │ │ 上次备份…  │ │            │          │
│ │ ▶运行 ⚙设置│ │ ▶运行 ⚙设置│ │            │          │
│ │ ☁备份 ☁恢复│ │ ☁备份 ☁恢复│ │            │          │
│ └────────────┘ └────────────┘ └────────────┘          │
└──────────────────────────────────────────────────────┘
```
- 卡片网格,空状态引导「添加你的第一款游戏」
- 备份/恢复进行中:卡片内进度条 + 阶段文字(扫描中…打包中…上传中…),该卡按钮禁用
- 右键卡片:编辑 / 移除 / 重新定位 exe / 打开存档目录
- 底部状态栏:最近操作结果;详细日志写 `%APPDATA%\SaveSync\logs\sync_YYYYMMDD.log`(保留 7 天),设置里可打开

### 5.2 游戏设置对话框
- 名称(可改)/ exe(重新定位)/ 启动参数
- 存档路径列表:每行 = 锚点下拉 + 相对路径输入 + 浏览按钮 + 删除;底部 [+ 添加路径]
- 高级(可折叠):运行进程名列表(默认 exe 名)
- 实时校验:显示「检测到 N 个文件 / X MB」

### 5.3 总设置对话框
- WebDAV:URL / 用户名 / 密码(掩码+👁切换)/ [测试连接] / 忽略证书错误(勾选+风险说明)
- 同步:历史保留份数 / 本地备份保留份数 / 冲突确认 / 压缩级别
- 数据:配置文件路径 / 打开配置目录 / 清空本地备份
- 测试连接结果:连通性 / 认证状态 / 根目录可写性 / 延迟

### 5.4 错误反馈分类(统一 toast/对话框)
| 错误 | 提示 |
|---|---|
| 401 | 用户名或密码错误,请检查总设置 |
| 证书校验失败 | 提示开启「忽略证书错误」(并说明风险) |
| 连接超时/网络错误 | 检查 NAS 是否在线 / 地址是否正确 |
| 507 磁盘满 | NAS 空间不足,建议清理历史版本 |
| 文件被占用 | 列出具体文件,提示先关闭游戏 |
| zip 损坏 | 中止恢复(本地未被改动),建议重新备份 |

---

## 6. 技术选型

| 组件 | 选择 | 说明 |
|---|---|---|
| 语言 | Python 3.11 | 环境已有 |
| UI | PySide6 | LGPL,与 VoiceTransl 同路线(PyQt 系) |
| WebDAV | `webdav4`(sync client) | 基于 httpx;支持 MKCOL/PUT/GET/MOVE/COPY/PROPFIND/DELETE |
| SSL 忽略 | 底层 httpx `verify=False` | 仅当 ignore_cert 开启 |
| 密码 | ctypes 调 `CryptProtectData` / `CryptUnprotectData` | 零依赖 DPAPI |
| 进程检测 | `psutil` | 按进程名匹配 watch_process |
| 图标提取 | pywin32 `win32gui.ExtractIconEx` → PIL 转 PNG | lnk 用 `win32com.client`(IShellLink)解析目标 |
| exe 元数据 | `win32api.GetFileVersionInfo` | 取 ProductName/FileDescription |
| 打包 | PyInstaller `--onefile --windowed` | 带图标 + 版本信息 |
| 测试 | pytest + `wsgidav` | 本地起 WebDAV 服务器做端到端往返测试 |

依赖清单:`PySide6`, `webdav4`, `psutil`, `pywin32`, `Pillow`(开发:`pytest`, `wsgidav`)

---

## 7. 边界情况与失败处理矩阵

| 场景 | 行为 |
|---|---|
| 备份时存档路径不存在 | 警告该条目并跳过,其余正常 |
| 恢复时存档路径不存在 | 自动创建目录 |
| 备份中游戏启动/存档被占用 | 列出占用文件,提示关闭游戏后重试 |
| 上传中断 | 清理 tmp 残留,重试;NAS 上永远保留完整 latest.zip |
| games.json 损坏 | 启动时自动备份 `.bak` 并重建空配置,提示用户 |
| 中文/特殊字符文件名 | zip 使用 UTF-8 标志;WebDAV URL 统一 UTF-8 编码 |
| 存档含符号链接/硬链接 | 打包时按普通文件处理,恢复时跳过特殊条目(zip-slip 防护顺带处理) |
| 两台电脑 game_id 不一致 | 手动添加同款游戏时 id 规则一致(exe 文件名),天然对齐;改名后 NAS 旧目录需手动清理 |

---

## 8. 里程碑

- **M1(MVP,第一版)**:添加/运行/备份/恢复/总设置 + 本地 backup 回滚 + 历史版本保留
- **M2(第二版增强)**:指定版本恢复(从 history 列表选择任意历史备份恢复,而非只恢复最新)、日志查看面板、一键全部备份
- **M3(可选)**:文件级差异对比、多 NAS 配置、定时备份

---

## 9. 实现计划(M1,确认后按 TDD 节奏执行)

1. 项目脚手架:`pyproject.toml`、依赖安装、PySide6 空窗口
2. 数据层:settings/games JSON 读写 + 原子写 + DPAPI 密码加解密(单测:换用户名展开、原子写)
3. WebDAV 封装:`webdav4` 客户端工厂(认证/忽略证书/超时)+ 错误分类 + 重试(单测:mock 客户端)
4. 存档工具:锚点展开、扫描统计、zip 打包/解压 + zip-slip 防护(单测:锚点矩阵、恶意 zip)
5. 备份流程服务(单测:变化检测、历史清理)
6. 恢复流程服务(单测:backup 迁移与按份数淘汰)
7. UI:主窗口卡片 + 添加游戏向导 + 游戏设置对话框 + 总设置对话框 + 后台线程进度
8. 图标/名称提取集成
9. 端到端:pytest + wsgidav 本地服务器完整备份→恢复往返,文件内容逐一 hash 对比
10. PyInstaller 打包 + 真 NAS(群晖)冒烟测试 + 双机用户名不同场景实测

---

## 10. 已确认决策(2026-08-17)

1. 技术栈:A — Python 3.11 + PySide6 + webdav4,打包单 exe
2. 恢复语义:全量替换(旧存档移入本地 backup 按份数兜底),已删除严格镜像
3. 历史版本份数:总设置中手动指定,默认 5
4. 指定版本恢复:M2 再做,MVP 只恢复 latest
5. Steam 支持:不需要,游戏均为本地 exe,启动方式只保留 exe 直启
6. 存档 >2GB 的极端情况:MVP 全量 zip 可接受(存档普遍远小于此)
