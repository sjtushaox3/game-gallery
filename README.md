# 游戏截图陈列馆 · Game Gallery

个人跨平台游戏截图展示网站，自动收录本机各盘中的 **Steam、Epic、Ubisoft Connect、EA、Xbox Game Bar、Rockstar、Minecraft (HMCL)** 等游戏截图，按 **11 种游戏类型**、**平台**与**时间轴**分类展示，并部署在 GitHub Pages 上。

- 在线访问：<https://sjtushaox3.github.io/game-gallery/>
- 原图始终保留在原本的磁盘目录中，不会被移动或修改。
- 仓库内仅保存压缩后的均衡高清 WebP 缩略图（`640px` 宽）与大图（最长边 `1600px`）。

## 目录结构

```text
game-screenshot-gallery/
├── index.html                  # 主页面（零构建，直接托管到 GitHub Pages）
├── styles.css                  # 暗色影院风格样式
├── app.js                      # 分类筛选、搜索、游戏详情页、时光轴与灯箱预览
├── data/
│   ├── games_config.json       # 游戏中文名 / 英文名 / 分类 / 标签（手动修改会被保留）
│   ├── steam_cache.json        # Steam AppID 元数据缓存
│   └── library.json            # 自动生成的图库清单
├── assets/
│   ├── covers/                 # 每款游戏的 16:9 精选封面 WebP
│   ├── thumbs/                 # 缩略图 WebP
│   └── full/                   # 高清预览图 WebP
├── scripts/
│   ├── sources.json            # 扫描路径配置（支持随时新增文件夹）
│   ├── fetch_steam_cloud.py    # 拉取 Steam 云端公开截图（需 $env:STEAM_API_KEY）
│   └── sync_screenshots.py     # 增量扫描、去重、转码与清单生成脚本
└── update.ps1                  # 一键同步脚本（加 -Push 自动提交并推送）
```

## 以后有新截图怎么更新？

1. 直接在聊天里告诉我「更新一下游戏截图网站」，或者在本目录运行：

   ```powershell
   # 仅本地增量更新
   .\update.ps1

   # 增量更新并自动提交推送到 GitHub Pages
   .\update.ps1 -Push
   ```

2. 脚本会自动完成以下操作：
   - 扫描 `scripts/sources.json` 中配置的所有 Steam / Epic / Ubisoft / EA / 本地截图目录；
   - 对新出现的 Steam AppID 自动调用 Steam 商店 API 获取中文名、英文名与类型并写入 `data/games_config.json`；
   - 自动按 SHA-256 与感知哈希（dHash）去除跨平台重复截图（保留更高清/无损的那一份）；
   - **增量转码**：已经生成过的 WebP 直接跳过，仅处理新增截图；
   - 提示 `C:\Users\10498\Pictures\Screenshots` 里未归类的新截图，避免遗漏。

## 自定义游戏分类或新增来源

- 修改某款游戏的中文名、类型或标签：编辑 `data/games_config.json` 中对应条目后重新运行 `sync_screenshots.py`。
- 新增其它游戏/平台的截图文件夹：在 `scripts/sources.json` 的 `extra_sources` 中追加一项即可。
