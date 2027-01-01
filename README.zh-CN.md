<div align="center">

# Image2Room

**用一张照片或几句描述，生成能漫游、能编辑的离线 3D 房间。**

[![CI](https://github.com/ZeshenTian/image2room/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ZeshenTian/image2room/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/ZeshenTian/image2room?include_prereleases&color=16796f)](https://github.com/ZeshenTian/image2room/releases)
![Node.js](https://img.shields.io/badge/Node.js-22.13%2B-43853d?logo=nodedotjs&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11-3776ab?logo=python&logoColor=white)
![Blender](https://img.shields.io/badge/Blender-4.2_LTS-e87d0d?logo=blender&logoColor=white)
![Three.js](https://img.shields.io/badge/Three.js-WebGL_2-222222?logo=threedotjs)

[English](README.md) · [安装 Skill](#一行安装-skill) · [Agent 使用手册](docs/CODING_AGENTS.md#中文使用指南) · [快速体验](#快速体验) · [Web Studio](#web-studio) · [Blender 建房](#blender-建房)

<img src="docs/media/reading-room.png" width="49%" alt="内置阅读室的漫游视角，窗边有落地灯和蓝沙发"> <img src="docs/media/reading-room-top.png" width="49%" alt="阅读室俯视图，沙发和书桌之间留有通道">

*[傍晚阅读室](skills/image2room/reading-room.json) · 同一间房的漫游与俯视实机画面*

</div>

## 一行安装 Skill

在你的项目目录里运行下面的命令。[Image2Room Skill](skills/image2room/SKILL.md) 需要 Node.js 22.13+ 和 npm，无需 Blender 或额外的模型密钥。

```sh
npx skills add ZeshenTian/image2room --skill image2room
```

按提示选择 Agent 和安装范围，在项目里新开会话。Codex 用 `$image2room`，Claude Code 用 `/image2room`。附上照片，试试这句话。

> $image2room 保留照片左边的蓝沙发和窗户，右边放一张书桌，窗前留出能走过去的空地。做成傍晚，落地灯要能点亮和关闭。给我离线网页和可编辑的房间文件。

## 快速体验

用 Git 和 Node.js 22.13+ 就能生成上图的阅读室，无需安装 Agent。首次安装依赖需要联网。

```sh
git clone https://github.com/ZeshenTian/image2room.git
cd image2room
npm start
```

终端会打印两个文件的完整路径。用支持 WebGL 2 的浏览器打开 **index.html**，按 **WASD** 走动，拖动画面转头。点 **Reading Floor Lamp** 开关灯，切到「俯视」，选中家具再点「右 10cm」。点「保存」下载修改后的 JSON，下次点「导入」继续。每次运行都会在 `artifacts/` 下新建目录。

## 换成自己的房间

| 你手头有什么 | 怎么做 |
| --- | --- |
| 一张照片 | 发给能看图的 Agent，标出一定要保留的家具和想改的地方。单张照片只能估算尺寸和遮挡部分。 |
| 只有想法 | 告诉 Agent 房间大小和用途，例如「4 米 × 5 米的书房，书桌朝窗，进门到书桌之间留条路」。 |
| 已经改过的房间 | 把最新保存的 JSON 发给 Agent，说明只改哪里。保留原文件，方便对比。 |
| 不支持 Skill 的编程工具 | 在克隆的仓库中让它先读 [SKILL.md](skills/image2room/SKILL.md)。[使用手册](docs/CODING_AGENTS.md#中文使用指南)有完整提示词和命令。 |

Agent 负责看图、估算布局。本地程序检查摆放和通道，用 Three.js 生成家具及离线网页。**index.html** 可单独打开，**room.json** 用来继续修改。照片由你选择的 Agent 处理，适用它的隐私和计费规则。本地渲染器只计算照片摘要用于记录来源。

## Web Studio

需要导出 GLB 时，可以在仓库根目录启动独立的 Web Studio，里面有三间预建房间。

```sh
npm run studio
```

打开终端显示的网址，点 **Before** 对照原图，切换 **Day / Evening**，用 **Edit** 编辑。刷新或切换房间前请导出。**Export GLB** 保存模型和材质，光照贴图单独存放。**Export Spec** 保存供 Blender 重新烘焙的 `scene_spec.json`。它和 Skill 的 `room.json` 格式不同，不能直接互相导入。

<img src="docs/media/modern-living-day.png" width="49%" alt="Studio 客厅日景"> <img src="docs/media/modern-living-evening.png" width="49%" alt="Studio 客厅傍晚">

## Blender 建房

另装 Python 3.11 和 [Blender 4.2 LTS](https://www.blender.org/download/lts/4-2/)。如果命令行找不到 Blender，把 `BLENDER_BIN` 指向可执行文件。在 macOS 或 Linux 的仓库根目录运行以下命令，使用[卧室照片和九件物品的标注](examples/first-room/README.md)，无需 API 密钥。

```bash
bash scripts/install.sh
npm run studio:build
.venv/bin/image2room build apps/studio/public/demos/cozy-bedroom/before.jpg \
  --reuse-proposals examples/first-room/proposals.json \
  --geometry lite --quality fast --out artifacts/studio-rooms/first-room
.venv/bin/image2room studio --host 127.0.0.1 --port 8787 --workspace artifacts/studio-rooms
```

打开[本地 Studio](http://127.0.0.1:8787/)，选择 **Local → First Room**。服务没有登录保护，请只监听本机。用 Python CLI 直接识别自己的照片会将照片发给模型服务商，即使选 fast 也可能收费。详见[服务商配置](README.md#use-your-own-photo)。

## 更多文档

[架构](docs/ARCHITECTURE.md) · [排错](RUNBOOK.md) · [验收](docs/ACCEPTANCE.md) · [贡献](CONTRIBUTING.md) · [安全](SECURITY.md)

## 许可证

项目代码和 Skill 使用 [MIT](LICENSE)，Blender 工作进程使用 [GPL-3.0-or-later](engine/blender_worker/LICENSE)。另见[素材来源](docs/ASSETS.md)和[第三方声明](apps/studio/public/THIRD_PARTY_NOTICES.txt)。
