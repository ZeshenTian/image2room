# Image2Room for coding agents

[中文使用指南](#中文使用指南) · [README](../README.md) · [Skill instructions](../skills/image2room/SKILL.md)

## Install in a project

Run one command in the project where you want to create rooms. Use Node.js 22.13+ with npm. The [Skills CLI](https://github.com/vercel-labs/skills) can install from GitHub without cloning the rest of Image2Room into your project.

```sh
npx skills add ZeshenTian/image2room --skill image2room
```

Choose the agent you use and project scope. If you already cloned the repository, use `npx skills add . --skill image2room` inside it instead. Review the installation prompt and reopen the session in that project.

| Host | Project entry | First message |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/skills/) | `.agents/skills/image2room/SKILL.md` | `$image2room Build a small study with a window and a working desk lamp.` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `.claude/skills/image2room/SKILL.md` | `/image2room Make a reading nook from the attached photo. Keep the window.` |
| Cursor or another terminal-capable agent | Open the clone and point the agent to `skills/image2room/SKILL.md` | `Read skills/image2room/SKILL.md and follow it to build the attached room. Run the commands and return the files.` |

The Skill includes the renderer, layout solver, furniture catalog, dependency lockfile and a sample. On first use the agent installs dependencies inside the skill. The generated HTML works offline. After dependency installation, local builds work offline too. For a no-install read of the workflow, open [SKILL.md](../skills/image2room/SKILL.md).

## Three requests to try

1. **Photo** — “Use the attached photo. Keep the pale chair to the right of the window, the blue sofa on the left and the long TV cabinet. Mark what you inferred. Check that I can reach the window.”
2. **Text** — “Design a 4 × 5 metre evening study. Put a desk against the east wall, a switchable floor lamp by the armchair and a rug in the centre. Give me the offline HTML and JSON.”
3. **Revision** — “Use the attached saved room. Move the chair 20 cm toward the window. Keep everything else fixed. Test the walkway and deliver a new copy.”

An image-capable agent must actually inspect the photo. For sensitive photos, check the host's data policy before attaching them. A text-only agent can use dimensions and a furniture list. Image2Room uses procedural models and approximate dimensions. Keep the source layout, saved JSON and HTML together for revisions. Review scene labels and metadata before sharing the HTML.

## Run the same workflow by hand

From the repository root, run `npm start` once. It installs the Skill dependencies and builds a demo. For the [living room photo](../apps/studio/public/demos/modern-living/before.jpg), we estimated the furniture positions in [living-layout.json](living-layout.json). Try the complete command with that pair.

```sh
npm run room -- docs/living-layout.json artifacts/living --photo apps/studio/public/demos/modern-living/before.jpg
```

The layout determines the objects. The optional `--photo` records a SHA-256 digest. It never drives recognition. For your own layout, copy [reading-room.json](../skills/image2room/reading-room.json), change the objects, then pass your layout as the first argument. To create an alternate version from the saved scene, edit a copy or repack it directly.

```sh
npm run room -- skills/image2room/reading-room.json artifacts/study
npm run room -- artifacts/study/room.json artifacts/study-copy
```

Open the printed HTML file. **漫游** walks, **俯视** shows the plan, **编辑** toggles the inspector, **保存** downloads JSON, and **导入** reloads it. Use a fresh output directory each time. If a build fails, inspect the object ID and suggested action, move the blocking item and retry. A successful check covers the layout. Open the result to judge resemblance and interactions.

## 中文使用指南

在准备做房间的项目目录里运行下面这一行，按提示选择 Codex 或 Claude Code 和项目范围。已有仓库时也可以在仓库根目录把 `ZeshenTian/image2room` 换成 `.`。

```sh
npx skills add ZeshenTian/image2room --skill image2room
```

首次运行需要 Node.js 22.13+ 和 npm。新开会话，从下面挑一句直接发给 Agent。

**Codex，附一张照片**

> $image2room 请先看这张客厅照片。保留左侧蓝沙发、右侧电视柜和窗边的浅色椅子。留出走到窗前的通道，把看不见的部分标成推测。实际生成并打开检查，给我 index.html 和 room.json 的路径。

**Claude Code，只有文字**

> /image2room 做一间 4 米 × 5 米的傍晚书房，靠右墙放书桌，椅子旁有能开关的落地灯，中央留空。生成可离线打开的网页和 JSON，检查从入口能不能走到书桌。

**Cursor 等能读文件、执行终端命令的 Agent**

> 请先读当前仓库的 skills/image2room/SKILL.md，按里面的步骤把附图做成可漫游的房间。不要调用额外付费服务。实际运行建房命令，交付文件并列出没有验证的部分。

**继续改，附最新保存的 JSON**

> 把窗边的椅子朝窗户挪 20 厘米，其他家具不动。保留原件，重新检查通道，给我新版网页和 JSON。

### 如何判断成功

- 安装后找不到 Skill 时，检查当前项目的 `.agents/skills/image2room/SKILL.md` 或 `.claude/skills/image2room/SKILL.md`，再从该项目重开会话。也可以直接让 Agent 读取仓库里的源文件。
- 首次使用时 Agent 会在 Skill 目录安装锁定版本的依赖。照片要交给能看图的 Agent，图片隐私和费用按宿主服务处理。无法看图时可以提供尺寸和家具清单。
- 想自己复现就先跑 `npm start`，再照[上面的示例](#run-the-same-workflow-by-hand)运行。真正决定摆放的是布局 JSON，`--photo` 只记录照片摘要。换照片时要重新看图写布局。
- 用浏览器打开生成的 HTML，走到目标位置，试一次开灯或移家具，再点「保存」。下次用下载的 JSON 继续。出现 `EEXIST` 就换一个新输出目录。遇到通道报错，按物件 ID 调整布局。
- Skill 的 `room.json` 用于离线网页。要用 Blender 烘焙、导出 GLB，走[独立的 Studio 流程](../README.zh-CN.md#web-studio)。
